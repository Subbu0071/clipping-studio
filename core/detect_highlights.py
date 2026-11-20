"""Detect heuristic highlight candidates and optionally export them."""

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

from core.batch_clips import run_batch
from core.clip_video import ClipError, media_duration, probe_media
from core.semantic_highlights import detect_smart_or_fallback


PTS_RE = re.compile(r"pts_time:([0-9.+-]+)")
SCORE_RE = re.compile(r"lavfi\.scd\.score=([0-9.+-]+)")
RMS_RE = re.compile(r"lavfi\.astats\.Overall\.RMS_level=([0-9.+-]+|-inf)")


def run_command(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise ClipError(f"Could not execute {command[0]}: {exc}") from exc


def _require_tools():
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise ClipError("Both ffmpeg and ffprobe must be available on PATH")


def _scene_scores(input_path):
    result = run_command(
        [
            "ffmpeg", "-hide_banner", "-i", str(input_path), "-vf",
            "scdet=threshold=0,metadata=print:file=-", "-an", "-f", "null", "NUL",
        ]
    )
    if result.returncode != 0:
        raise ClipError(f"Scene detection failed: {result.stderr.strip()}")
    scores = []
    timestamp = None
    for line in result.stderr.splitlines():
        pts_match = PTS_RE.search(line)
        if pts_match:
            timestamp = float(pts_match.group(1))
        score_match = SCORE_RE.search(line)
        if score_match and timestamp is not None:
            score = float(score_match.group(1))
            if score > 0:
                scores.append((timestamp, score))
    return scores


def _audio_activity(input_path):
    metadata = probe_media(input_path)
    if not any(stream.get("codec_type") == "audio" for stream in metadata.get("streams", [])):
        return []
    result = run_command(
        [
            "ffmpeg", "-hide_banner", "-i", str(input_path), "-vn", "-af",
            "astats=metadata=1:reset=1,ametadata=print:file=-", "-f", "null", "NUL",
        ]
    )
    if result.returncode != 0:
        raise ClipError(f"Audio activity detection failed: {result.stderr.strip()}")
    activity = []
    timestamp = None
    for line in result.stderr.splitlines():
        pts_match = PTS_RE.search(line)
        if pts_match:
            timestamp = float(pts_match.group(1))
        rms_match = RMS_RE.search(line)
        if rms_match and timestamp is not None and rms_match.group(1) != "-inf":
            rms = float(rms_match.group(1))
            if math.isfinite(rms):
                activity.append((timestamp, rms))
    return activity


def _normalise(values):
    if not values:
        return {}
    numbers = [value for _, value in values]
    low, high = min(numbers), max(numbers)
    if high == low:
        return {timestamp: 1.0 for timestamp, _ in values}
    return {timestamp: (value - low) / (high - low) for timestamp, value in values}


def _near_score(timestamp, scores):
    return max((score for point, score in scores if abs(point - timestamp) <= 1.0), default=0.0)


def detect_candidates(input_path, max_clips, min_duration, max_duration):
    if max_clips <= 0:
        raise ClipError("--max-clips must be greater than zero")
    if min_duration <= 0 or max_duration <= 0 or min_duration > max_duration:
        raise ClipError("clip durations must be positive and minimum must not exceed maximum")
    if not input_path.is_file():
        raise ClipError(f"Input file does not exist: {input_path}")
    metadata = probe_media(input_path)
    duration = media_duration(metadata)
    scene_scores = _scene_scores(input_path)
    audio_scores = _audio_activity(input_path)
    audio_normalised = _normalise(audio_scores)

    event_points = {round(timestamp, 3) for timestamp, score in scene_scores if score >= 5.0}
    event_points.update(round(timestamp, 3) for timestamp in audio_normalised)
    if not event_points:
        event_points = {round(duration * fraction, 3) for fraction in (0.25, 0.5, 0.75)}

    clip_duration = min(max_duration, duration)
    if clip_duration < min_duration:
        clip_duration = duration
    candidates = []
    scene_normalised = _normalise(scene_scores)
    for point in event_points:
        start = max(0.0, min(point - clip_duration * 0.35, duration - clip_duration))
        scene_score = max(
            (value for timestamp, value in scene_normalised.items() if abs(timestamp - point) <= 1.0),
            default=0.0,
        )
        audio_score = max(
            (value for timestamp, value in audio_normalised.items() if abs(timestamp - point) <= 1.0),
            default=0.0,
        )
        score = 0.7 * scene_score + 0.3 * audio_score
        candidates.append({"start": start, "duration": clip_duration, "score": score})

    selected = []
    for candidate in sorted(candidates, key=lambda item: (-item["score"], item["start"])):
        end = candidate["start"] + candidate["duration"]
        if any(candidate["start"] < item["start"] + item["duration"] and end > item["start"] for item in selected):
            continue
        selected.append(candidate)
        if len(selected) == max_clips:
            break
    selected.sort(key=lambda item: item["start"])
    return [
        {
            "start": round(item["start"], 3),
            "duration": round(item["duration"], 3),
            "title": f"Highlight {index}",
            "filename": f"highlight_{index:02d}.mp4",
        }
        for index, item in enumerate(selected, start=1)
    ]


def detect_for_mode(input_path, max_clips, min_duration, max_duration, mode="basic", work_dir=None, transcript_path=None, whisper_bin=None, whisper_model=None, language="auto", weights=None):
    if mode == "basic":
        return detect_candidates(input_path, max_clips, min_duration, max_duration), {"mode": "basic", "fallback": False}
    return detect_smart_or_fallback(input_path, max_clips, min_duration, max_duration, work_dir, transcript_path, whisper_bin, whisper_model, language, weights)


def parse_args():
    parser = argparse.ArgumentParser(description="Detect heuristic highlight candidates from a video.")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-manifest", required=True, type=Path)
    parser.add_argument("--max-clips", required=True, type=int)
    parser.add_argument("--min-duration", type=float, default=3.0)
    parser.add_argument("--max-duration", type=float, default=8.0)
    parser.add_argument("--export-dir", type=Path, help="Also export candidates with batch_clips.py")
    parser.add_argument("--mode", choices=("basic", "smart"), default="basic")
    parser.add_argument("--transcript", type=Path, help="Existing transcript.v1 JSON for deterministic smart detection")
    parser.add_argument("--work-dir", type=Path, default=Path(".transcription"))
    parser.add_argument("--whisper-bin")
    parser.add_argument("--whisper-model")
    parser.add_argument("--language", default="auto")
    parser.add_argument("--transcript-weight", type=float, default=0.45)
    parser.add_argument("--hook-weight", type=float, default=0.25)
    parser.add_argument("--scene-weight", type=float, default=0.20)
    parser.add_argument("--audio-weight", type=float, default=0.10)
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        _require_tools()
        weights = {"transcript_coherence": args.transcript_weight, "hook_quality": args.hook_weight, "scene_change": args.scene_weight, "audio_activity": args.audio_weight}
        manifest, info = detect_for_mode(args.input, args.max_clips, args.min_duration, args.max_duration, args.mode, args.work_dir, args.transcript, args.whisper_bin, args.whisper_model, args.language, weights)
        args.output_manifest.parent.mkdir(parents=True, exist_ok=True)
        args.output_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"Detected {len(manifest)} {info['mode']} highlight candidates in {args.output_manifest}")
        if info.get("fallback"):
            print(f"Smart transcription unavailable; used basic fallback: {info['reason']}", file=sys.stderr)
        if args.export_dir:
            results = run_batch(args.input, args.output_manifest, args.export_dir)
            failures = sum(not success for _, success, _ in results)
            if failures:
                return 1
    except (ClipError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
