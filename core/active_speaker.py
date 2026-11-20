"""Experimental, fail-closed audio/visual speaker evidence utilities.

This module is deliberately disconnected from production crop planning. Inputs
are observations from an external evaluator; Haar boxes and loudness alone are
not accepted as speech attribution evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class EvidenceConfig:
    minimum_window_seconds: float = 1.0
    minimum_observations: int = 3
    minimum_score: float = 0.65
    minimum_margin: float = 0.20
    maximum_gap_seconds: float = 0.75
    hold_seconds: float = 1.5


@dataclass(frozen=True)
class ActiveSpeakerDecision:
    timestamp: float
    track_id: int | None
    available: bool
    evidence_score: float | None
    reason: str
    diagnostics: dict


class AudioActivityAnalyzer:
    """Gate decisions on externally validated speech activity observations."""
    def __init__(self, config=EvidenceConfig()):
        self.config = config

    def analyze(self, timestamp, speech_active=None, source="unknown"):
        if not _valid_time(timestamp):
            return {"timestamp": timestamp, "available": False, "speech_like": None,
                    "confirmed_speech": False, "reason": "invalid timestamp"}
        if source != "validated_vad" or speech_active is None:
            return {"timestamp": float(timestamp), "available": False,
                    "speech_like": None, "confirmed_speech": False,
                    "reason": "No validated VAD; energy is not confirmed speech"}
        return {"timestamp": float(timestamp), "available": True,
                "speech_like": bool(speech_active), "confirmed_speech": False,
                "reason": "VAD activity is speech-like timing, not diarization"}


class VisualSpeechMotionAnalyzer:
    """Accept explicitly measured lower-face motion only; Haar boxes are insufficient."""
    def analyze(self, observations):
        result = {}
        for item in observations:
            track = item.get("track_id")
            stamp = item.get("timestamp")
            motion = item.get("mouth_motion")
            reliable = (isinstance(track, int) and _valid_time(stamp)
                        and isinstance(motion, (int, float)) and math.isfinite(motion)
                        and item.get("landmarks_valid") is True
                        and item.get("stable_face") is True)
            if reliable:
                result.setdefault(float(stamp), {})[track] = max(0.0, min(1.0, float(motion)))
        return result


class SpeakerEvidenceFusion:
    def __init__(self, config=EvidenceConfig()):
        self.config = config

    def decide(self, timestamp, speech, visual_by_time, visible_track_ids,
               scene_cut=False, previous_track_id=None, held_seconds=0.0):
        if not _valid_time(timestamp):
            return ActiveSpeakerDecision(timestamp, None, False, None,
                                         "invalid timestamp", {})
        if scene_cut:
            previous_track_id, held_seconds = None, 0.0
        if not speech or not speech.get("available") or not speech.get("speech_like"):
            return ActiveSpeakerDecision(float(timestamp), None, False, None,
                                         "speech activity unavailable or inactive", {})
        stamp = float(timestamp)
        samples = [(time, scores) for time, scores in visual_by_time.items()
                   if _valid_time(time) and abs(float(time) - stamp) <= self.config.maximum_gap_seconds]
        tracks = sorted(set(visible_track_ids or ()))
        if len(samples) < self.config.minimum_observations or not tracks:
            return ActiveSpeakerDecision(stamp, None, False, None,
                                         "insufficient aligned visual observations", {"samples": len(samples)})
        scores = {track: sum(sample.get(track, 0.0) for _, sample in samples) / len(samples)
                  for track in tracks}
        ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
        winner, value = ranked[0]
        margin = value - (ranked[1][1] if len(ranked) > 1 else 0.0)
        diag = {"samples": len(samples), "evidence_scores": scores, "margin": margin,
                "score_is_calibrated_probability": False}
        if value < self.config.minimum_score or margin < self.config.minimum_margin:
            return ActiveSpeakerDecision(stamp, None, False, value,
                                         "visual evidence is weak or ambiguous", diag)
        if previous_track_id is not None and previous_track_id != winner and held_seconds < self.config.hold_seconds:
            return ActiveSpeakerDecision(stamp, previous_track_id, True, scores.get(previous_track_id, 0.0),
                                         "switch held by hysteresis", diag)
        return ActiveSpeakerDecision(stamp, winner, True, value,
                                     "experimental aligned evidence candidate", diag)


def _valid_time(value):
    try:
        return math.isfinite(float(value)) and float(value) >= 0
    except (TypeError, ValueError):
        return False


def evaluate_predictions(intervals):
    """Score supplied labels; never infers or creates ground truth."""
    eligible = correct = predicted = false_switches = offscreen_false = 0
    previous_scene = previous_track = None
    for row in intervals:
        truth = row.get("speaking_track_id")
        pred = row.get("predicted_track_id")
        if truth not in (None, "unknown", "offscreen"):
            eligible += 1
            if pred is not None:
                predicted += 1
                correct += int(pred == truth)
        elif truth in (None, "unknown", "offscreen") and pred is not None:
            offscreen_false += 1
        scene = row.get("scene_id")
        if pred is not None and scene == previous_scene and previous_track is not None and pred != previous_track:
            false_switches += 1
        if pred is not None:
            previous_track = pred
        previous_scene = scene
    return {"eligible_intervals": eligible, "predicted_intervals": predicted,
            "correct_predictions": correct,
            "accuracy_when_predicted": correct / predicted if predicted else None,
            "coverage": predicted / eligible if eligible else 0.0,
            "abstention_rate": 1 - predicted / eligible if eligible else None,
            "false_speaker_switches": false_switches,
            "false_offscreen_attributions": offscreen_false,
            "accuracy_status": "MEASURED_FROM_SUPPLIED_LABELS" if eligible else "NOT MEASURED"}
