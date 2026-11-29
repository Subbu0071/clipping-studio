"""Create multiple vertical clips from a JSON manifest."""

import argparse
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

from core.clip_video import (
    ClipError,
    create_clip,
    media_duration,
    probe_media,
    verify_output,
)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Create centered 1080x1920 clips from a JSON manifest."
    )
    parser.add_argument("--input", required=True, type=Path, help="Input video path")
    parser.add_argument("--manifest", required=True, type=Path, help="JSON manifest path")
    parser.add_argument("--output-dir", required=True, type=Path, help="Output directory")
    return parser.parse_args()


def load_manifest(path):
    if not path.is_file():
        raise ClipError(f"Manifest file does not exist: {path}")
    try:
        with path.open("r", encoding="utf-8-sig") as manifest_file:
            manifest = json.load(manifest_file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ClipError(f"Could not read manifest: {exc}") from exc
    if not isinstance(manifest, list) or not manifest:
        raise ClipError("Manifest must be a non-empty JSON array")
    return manifest


def _number(value, field, index):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClipError(f"Manifest entry {index}: {field} must be a number")
    if not math.isfinite(value):
        raise ClipError(f"Manifest entry {index}: {field} must be finite")
    return float(value)


def _safe_filename(value, index):
    if not isinstance(value, str) or not value.strip():
        raise ClipError(f"Manifest entry {index}: filename must be a non-empty string")
    filename = value.strip()
    path = Path(filename)
    if path.name != filename or filename in {".", ".."}:
        raise ClipError(f"Manifest entry {index}: unsafe output filename: {filename}")
    if path.suffix.lower() != ".mp4":
        raise ClipError(f"Manifest entry {index}: output filename must end in .mp4")
    return filename


def validate_manifest(manifest, input_path, input_duration, output_dir=None):
    input_resolved = input_path.resolve()
    destination_dir = (output_dir or Path.cwd()).resolve()
    validated = []
    output_names = set()
    for index, entry in enumerate(manifest, start=1):
        if not isinstance(entry, dict):
            raise ClipError(f"Manifest entry {index}: must be an object")
        start = _number(entry.get("start"), "start", index)
        duration = _number(entry.get("duration"), "duration", index)
        filename = _safe_filename(entry.get("filename"), index)
        if start < 0:
            raise ClipError(f"Manifest entry {index}: start must be zero or greater")
        if duration <= 0:
            raise ClipError(f"Manifest entry {index}: duration must be greater than zero")
        if start >= input_duration:
            raise ClipError(f"Manifest entry {index}: start is beyond the input")
        if start + duration > input_duration + 0.25:
            raise ClipError(f"Manifest entry {index}: start plus duration exceeds the input")
        if filename.casefold() in output_names:
            raise ClipError(f"Manifest entry {index}: duplicate output filename: {filename}")
        output_names.add(filename.casefold())
        output_path = (destination_dir / filename).resolve()
        if output_path == input_resolved:
            raise ClipError(f"Manifest entry {index}: output would overwrite the input")
        title = entry.get("title")
        if title is not None and not isinstance(title, str):
            raise ClipError(f"Manifest entry {index}: title must be a string when provided")
        framing = entry.get("framing")
        if framing is not None and not isinstance(framing, dict):
            raise ClipError(f"Manifest entry {index}: framing must be an object when provided")
        layout = entry.get("layout")
        if layout is not None and not isinstance(layout, dict):
            raise ClipError(f"Manifest entry {index}: layout must be an object when provided")
        framing_mode = str(entry.get("framing_mode") or ((framing or {}).get("framing_mode") if isinstance(framing, dict) else "") or "full_content")
        if framing_mode not in {"auto_smart", "smart", "full_content", "blur_background", "solid_background", "center", "storytelling"}:
            raise ClipError(f"Manifest entry {index}: unsupported framing mode")
        storytelling = entry.get("storytelling")
        if storytelling is not None and not isinstance(storytelling, dict):
            raise ClipError(f"Manifest entry {index}: storytelling must be an object")
        validated.append({"start": start, "duration": duration, "filename": filename, "title": title, "framing": framing, "framing_mode": framing_mode, "layout": layout, "storytelling": storytelling})
    return validated


def run_batch(input_path, manifest_path, output_dir):
    if not input_path.is_file():
        raise ClipError(f"Input file does not exist: {input_path}")
    metadata = probe_media(input_path)
    input_duration = media_duration(metadata)
    manifest = load_manifest(manifest_path)
    entries = validate_manifest(manifest, input_path, input_duration, output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for entry in entries:
        output_path = output_dir / entry["filename"]
        label = entry["title"] or entry["filename"]
        try:
            create_clip(
                SimpleNamespace(
                    input=input_path,
                    start=entry["start"],
                    duration=entry["duration"],
                    output=output_path,
                    framing_plan=entry.get("framing"),
                    framing_mode=entry.get("framing_mode"),
                    layout_plan=entry.get("layout"),
                    storytelling=entry.get("storytelling"),
                )
            )
            verify_output(output_path, entry["duration"])
        except ClipError as exc:
            results.append((entry, False, str(exc)))
            print(f"FAIL: {label}: {exc}", file=sys.stderr)
        else:
            results.append((entry, True, f"created {output_path}"))
            print(f"SUCCESS: {label}: {output_path}")
    return results


def main():
    args = parse_args()
    try:
        results = run_batch(args.input, args.manifest, args.output_dir)
    except ClipError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    failures = sum(not success for _, success, _ in results)
    print(f"Batch complete: {len(results) - failures} succeeded, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
