"""Deterministic transcript-assisted highlight scoring for local media.

Transcript files use schema_version ``transcript.v1`` and contain timestamped
segments. Inference is intentionally an optional external whisper.cpp binary;
this module never installs software or downloads model weights.
"""

import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

from core.clip_video import ClipError, media_duration, probe_media


TRANSCRIPT_SCHEMA_VERSION = "transcript.v1"
SUPPORTED_LANGUAGES = {"auto", "en", "es", "fr", "de", "it", "pt", "nl", "ja", "ko", "zh", "ru"}
DEFAULT_WEIGHTS = {"transcript_coherence": 0.45, "hook_quality": 0.25, "scene_change": 0.20, "audio_activity": 0.10}
WORD_RE = re.compile(r"[\w']+", re.UNICODE)
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


class TranscriptionUnavailable(ClipError):
    """Raised when optional local transcription cannot be performed."""


def validate_transcript(data, video_duration=None):
    if not isinstance(data, dict) or data.get("schema_version") != TRANSCRIPT_SCHEMA_VERSION:
        raise ClipError(f"Transcript must use schema {TRANSCRIPT_SCHEMA_VERSION}")
    language = data.get("language", "auto")
    if language not in SUPPORTED_LANGUAGES:
        raise TranscriptionUnavailable(f"Unsupported transcript language: {language}")
    segments = data.get("segments")
    if not isinstance(segments, list):
        raise ClipError("Transcript segments must be an array")
    normalized = []
    previous_end = 0.0
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            raise ClipError(f"Transcript segment {index} must be an object")
        try:
            start = float(segment["start"])
            end = float(segment["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ClipError(f"Transcript segment {index} has invalid timing") from exc
        text = str(segment.get("text", "")).strip()
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            raise ClipError(f"Transcript segment {index} has invalid timing")
        if start < previous_end - 0.05:
            raise ClipError("Transcript segments must be ordered and non-overlapping")
        if video_duration is not None:
            start = min(start, video_duration)
            end = min(end, video_duration)
            if end <= start:
                continue
        normalized.append({"id": index, "start": start, "end": end, "text": text})
        previous_end = end
    return {"schema_version": TRANSCRIPT_SCHEMA_VERSION, "language": language, "segments": normalized}


def load_transcript(path, video_duration=None):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ClipError(f"Could not read transcript: {exc}") from exc
    if data.get("schema_version") != TRANSCRIPT_SCHEMA_VERSION and isinstance(data.get("transcription"), list):
        segments = []
        for item in data["transcription"]:
            offsets = item.get("offsets", {})
            start = float(offsets.get("from", 0)) / 1000
            end = float(offsets.get("to", start * 1000)) / 1000
            timestamps = item.get("timestamps", {})
            if timestamps.get("from") and "," in str(timestamps["from"]):
                start = _timestamp_text_to_seconds(timestamps["from"])
            if timestamps.get("to") and "," in str(timestamps["to"]):
                end = _timestamp_text_to_seconds(timestamps["to"])
            segments.append({"start": start, "end": end, "text": item.get("text", "")})
        data = {"schema_version": TRANSCRIPT_SCHEMA_VERSION, "language": data.get("language", "auto"), "segments": segments}
    return validate_transcript(data, video_duration)


def _timestamp_text_to_seconds(value):
    text = str(value).replace(",", ".")
    parts = text.split(":")
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return float(hours) * 3600 + float(minutes) * 60 + float(seconds)
    return float(text)


def _run(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise TranscriptionUnavailable(f"Could not execute {command[0]}: {exc}") from exc


def transcribe_video(input_path, work_dir, executable=None, model_path=None, language="auto"):
    metadata = probe_media(input_path)
    if not any(stream.get("codec_type") == "audio" for stream in metadata.get("streams", [])):
        raise TranscriptionUnavailable("Video has no audio stream")
    if language not in SUPPORTED_LANGUAGES:
        raise TranscriptionUnavailable(f"Unsupported transcription language: {language}")
    executable = executable or os.environ.get("WHISPER_CPP_BIN") or shutil.which("whisper-cli") or shutil.which("whisper-cpp")
    model_path = model_path or os.environ.get("WHISPER_CPP_MODEL")
    if not executable or not model_path or not Path(model_path).is_file():
        raise TranscriptionUnavailable("whisper.cpp binary or model is not configured")
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    audio_path = work_dir / "audio.wav"
    audio_result = _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(input_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio_path)])
    if audio_result.returncode != 0:
        raise TranscriptionUnavailable(f"FFmpeg audio preparation failed: {audio_result.stderr.strip()}")
    output_base = work_dir / "transcript"
    command = [str(executable), "-m", str(model_path), "-f", str(audio_path), "--output-json", "--output-file", str(output_base)]
    if language != "auto":
        command.extend(["-l", language])
    result = _run(command)
    if result.returncode != 0:
        raise TranscriptionUnavailable(result.stderr.strip() or "whisper.cpp transcription failed")
    candidates = [output_base.with_suffix(".json"), Path(str(output_base) + ".json")]
    transcript_path = next((path for path in candidates if path.is_file()), None)
    if transcript_path is None:
        raise TranscriptionUnavailable("whisper.cpp did not produce JSON output")
    return load_transcript(transcript_path, media_duration(metadata))


def _words(text):
    return {word.lower() for word in WORD_RE.findall(text) if len(word) > 2}


def _sentence_groups(segments):
    groups = []
    current = []
    for segment in segments:
        current.append(segment)
        if segment["text"].rstrip().endswith((".", "!", "?")):
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def _clamp_window(start, end, duration, min_duration, max_duration, group):
    start = max(0.0, min(start, duration))
    end = max(start, min(end, duration))
    if end - start < min_duration:
        target = min(max_duration, duration)
        center = (start + end) / 2
        start = max(0.0, min(center - target / 2, duration - target))
        end = min(duration, start + target)
    if end - start > max_duration:
        end = start + max_duration
    if group:
        aligned_end = group[-1]["end"]
        if aligned_end >= start + min_duration and aligned_end <= start + max_duration:
            end = min(duration, aligned_end)
    return round(start, 3), round(end, 3)


def build_semantic_candidates(transcript, duration, max_clips, min_duration, max_duration, scene_scores=None, audio_scores=None, weights=None):
    transcript = validate_transcript(transcript, duration)
    if max_clips <= 0 or min_duration <= 0 or max_duration < min_duration:
        raise ClipError("Invalid semantic clip limits")
    groups = _sentence_groups(transcript["segments"])
    if not groups:
        return []
    scene_scores = scene_scores or []
    audio_scores = audio_scores or []
    weights = dict(DEFAULT_WEIGHTS if weights is None else weights)
    if set(weights) != set(DEFAULT_WEIGHTS) or abs(sum(weights.values()) - 1.0) > 0.001 or any(value < 0 for value in weights.values()):
        raise ClipError("Semantic score weights must be non-negative and sum to 1")
    scene_max = max((score for _, score in scene_scores), default=1.0)
    audio_max = max((score for _, score in audio_scores), default=1.0)
    candidates = []
    for group in groups:
        text = " ".join(segment["text"] for segment in group).strip()
        words = _words(text)
        continuity = len(words) / max(1, len(WORD_RE.findall(text)))
        hook = min(1.0, (0.45 if "?" in text else 0.0) + (0.3 if re.search(r"\b(how|why|three|top|best|secret|you)\b", text.lower()) else 0.0) + (0.25 if len(words) >= 8 else 0.0))
        midpoint = (group[0]["start"] + group[-1]["end"]) / 2
        scene = max((score / scene_max for point, score in scene_scores if abs(point - midpoint) <= 1.5), default=0.0)
        audio = max((score / audio_max for point, score in audio_scores if abs(point - midpoint) <= 1.5), default=0.0)
        start, end = _clamp_window(group[0]["start"], group[-1]["end"], duration, min_duration, max_duration, group)
        breakdown = {"transcript_coherence": round(continuity, 3), "hook_quality": round(hook, 3), "scene_change": round(scene, 3), "audio_activity": round(audio, 3)}
        score = round(weights["transcript_coherence"] * continuity + weights["hook_quality"] * hook + weights["scene_change"] * scene + weights["audio_activity"] * audio, 3)
        reasons = ["coherent transcript segment"]
        if hook >= 0.5:
            reasons.append("strong question or hook wording")
        if scene > 0.5:
            reasons.append("near a scene change")
        if audio > 0.5:
            reasons.append("near elevated audio activity")
        candidates.append({"start": start, "duration": round(end - start, 3), "end": end, "score": score, "score_breakdown": breakdown, "reasons": reasons, "transcript_snippet": text[:280], "title": f"Smart highlight {len(candidates) + 1}", "filename": f"highlight_{len(candidates) + 1:02d}.mp4"})
    selected = []
    for candidate in sorted(candidates, key=lambda item: (-item["score"], item["start"])):
        if any(candidate["start"] < other["end"] and candidate["end"] > other["start"] for other in selected):
            continue
        selected.append(candidate)
        if len(selected) >= max_clips:
            break
    selected.sort(key=lambda item: item["start"])
    for index, candidate in enumerate(selected, 1):
        candidate["title"] = f"Smart highlight {index}"
        candidate["filename"] = f"highlight_{index:02d}.mp4"
    return selected


def detect_smart_or_fallback(input_path, max_clips, min_duration, max_duration, work_dir, transcript_path=None, executable=None, model_path=None, language="auto", weights=None):
    metadata = probe_media(input_path)
    duration = media_duration(metadata)
    try:
        transcript = load_transcript(transcript_path, duration) if transcript_path else transcribe_video(input_path, work_dir, executable, model_path, language)
        result = build_semantic_candidates(transcript, duration, max_clips, min_duration, max_duration, weights=weights)
        return result, {"mode": "smart", "fallback": False, "transcript": transcript}
    except (ClipError, OSError) as exc:
        from detect_highlights import detect_candidates
        return detect_candidates(input_path, max_clips, min_duration, max_duration), {"mode": "basic", "fallback": True, "reason": str(exc)}
