"""Create a vertically cropped short video with FFmpeg."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


EXPECTED_WIDTH = 1080
EXPECTED_HEIGHT = 1920
TIMESTAMP_TOLERANCE = 0.25


class ClipError(RuntimeError):
    """Raised when clipping cannot be completed or verified."""


def run_command(command):
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise ClipError(f"Could not execute {command[0]}: {exc}") from exc


def probe_media(path):
    result = run_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height,duration:format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or "unknown FFprobe error"
        raise ClipError(f"Could not read input media: {detail}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ClipError("FFprobe returned invalid metadata") from exc


def media_duration(metadata):
    duration = metadata.get("format", {}).get("duration")
    if duration is None:
        durations = [
            stream.get("duration")
            for stream in metadata.get("streams", [])
            if stream.get("duration") is not None
        ]
        duration = max(durations, default=None)
    try:
        return float(duration)
    except (TypeError, ValueError) as exc:
        raise ClipError("Input media has no usable duration") from exc


def parse_args():
    parser = argparse.ArgumentParser(
        description="Crop a video to a centered 1080x1920 vertical MP4 clip."
    )
    parser.add_argument("--input", required=True, type=Path, help="Input video path")
    parser.add_argument("--start", required=True, type=float, help="Start time in seconds")
    parser.add_argument("--duration", required=True, type=float, help="Clip duration in seconds")
    parser.add_argument("--output", required=True, type=Path, help="Output MP4 path")
    return parser.parse_args()


def validate_args(args, input_duration):
    if args.start < 0:
        raise ClipError("--start must be zero or greater")
    if args.duration <= 0:
        raise ClipError("--duration must be greater than zero")
    if args.start >= input_duration:
        raise ClipError("--start must be before the end of the input")
    if args.start + args.duration > input_duration + TIMESTAMP_TOLERANCE:
        raise ClipError("--start plus --duration exceeds the input duration")

    input_path = args.input.resolve()
    output_path = args.output.resolve()
    if input_path == output_path:
        raise ClipError("Output must not overwrite the input file")
    args.output.parent.mkdir(parents=True, exist_ok=True)


def create_clip(args):
    video_filter = content_fit_filter()
    plan = getattr(args, "framing_plan", None)
    framing_mode = getattr(args, "framing_mode", None) or (plan or {}).get("framing_mode") or "full_content"
    filter_graph = None
    graph_output = "vout"
    layout = getattr(args, "layout_plan", None)
    storytelling = getattr(args, "storytelling", None)
    if framing_mode == "storytelling":
        from services.storytelling_layout import storytelling_filter, validate_storytelling_settings
        metadata = probe_media(args.input)
        source_video = next((item for item in metadata.get("streams", []) if item.get("codec_type") == "video"), None) or {}
        checked_story = validate_storytelling_settings(storytelling or {}, source_video.get("width"), source_video.get("height"))
        filter_graph = storytelling_filter(checked_story)
        graph_output = "storyout"
    elif layout and layout.get("mode") in {"dual_stacked", "side_by_side"} and not layout.get("fallback"):
        filter_graph = layout_filter(layout)
        graph_output = "layoutout"
    else:
        if framing_mode in {"full_content", "blur_background", "solid_background"}:
            if framing_mode == "blur_background":
                filter_graph = content_blur_filter()
            else:
                video_filter = content_fit_filter(background="black")
        elif framing_mode == "center":
            video_filter = center_crop_filter()
        elif plan:
            video_filter = smart_crop_filter(plan)
        if layout and layout.get("mode") == "caption_safe":
            video_filter = caption_safe_filter(plan)
        if filter_graph is None:
            filter_graph = None
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        str(args.start),
        "-i",
        str(args.input),
        "-t",
        str(args.duration),
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        ("-filter_complex" if filter_graph else "-vf"),
        (filter_graph or video_filter),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(args.output),
    ]
    if filter_graph:
        command[command.index("-map"):command.index("-map") + 2] = ["-map", f"[{graph_output}]"]
    result = run_command(command)
    if result.returncode != 0:
        detail = result.stderr.strip() or "unknown FFmpeg error"
        raise ClipError(f"FFmpeg failed: {detail}")


def center_crop_filter():
    return "crop=ih*9/16:ih:(iw-ih*9/16)/2:0,scale=1080:1920"


def content_fit_filter(background="black"):
    """Preserve the complete source frame inside a 1080x1920 canvas."""
    foreground = "scale=1080:1920:force_original_aspect_ratio=decrease"
    color = background if background.startswith("#") or background in {"black", "white"} else "black"
    return f"{foreground},pad=1080:1920:(ow-iw)/2:(oh-ih)/2:{color}"


def content_blur_filter():
    """Blur only the background while fitting the complete source foreground."""
    return ("[0:v]split=2[bg][fg];[bg]scale=1080:1920:force_original_aspect_ratio=increase," 
            "crop=1080:1920,boxblur=20:2[blur];[fg]scale=1080:1920:force_original_aspect_ratio=decrease," 
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black[fit];[blur][fit]overlay=0:0[vout]")


def caption_safe_filter(plan=None):
    """Keep a centered portrait crop and reserve the lower caption region."""
    return smart_crop_filter(plan) if plan else center_crop_filter()


def _layout_expression(points, panel, axis):
    expression = str(int(points[-1][panel][axis]))
    for left, right in reversed(list(zip(points, points[1:]))):
        end = float(right["time"])
        span = end - float(left["time"])
        if span <= 0:
            continue
        start = int(left[panel][axis]); finish = int(right[panel][axis])
        value = f"{start}+({finish}-{start})*(t-{float(left['time']):.3f})/{span:.3f}"
        expression = f"if(lt(t,{end:.3f}),{value},{expression})"
    return expression


def layout_filter(plan):
    """Build a validated two-panel graph with independent aspect-safe crops."""
    from core.layouts import validate_layout_plan
    checked = validate_layout_plan(plan)
    mode = checked["mode"]
    points = checked["points"]
    width = checked["source_width"]
    height = checked["source_height"]
    panel_w = int(points[0]["a"]["width"])
    panel_h = int(points[0]["a"]["height"])
    ax, ay = _layout_expression(points, "a", "x"), _layout_expression(points, "a", "y")
    bx, by = _layout_expression(points, "b", "x"), _layout_expression(points, "b", "y")
    join = "vstack" if mode == "dual_stacked" else "hstack"
    out_a = "scale=1080:960" if mode == "dual_stacked" else "scale=540:1920"
    out_b = "scale=1080:960" if mode == "dual_stacked" else "scale=540:1920"
    return (f"[0:v]split=2[sa][sb];[sa]crop={panel_w}:{panel_h}:x='{ax}':y='{ay}',setpts=PTS-STARTPTS[ca];"
            f"[sb]crop={panel_w}:{panel_h}:x='{bx}':y='{by}',setpts=PTS-STARTPTS[cb];"
            f"[ca]{out_a}[va];[cb]{out_b}[vb];[va][vb]{join}=inputs=2[layoutout]")


def smart_crop_filter(plan):
    """Use FFmpeg's per-frame crop expressions for an analyzed trajectory."""
    try:
        from core.smart_reframe import crop_expression, validate_plan
        crop_w = int(plan["crop_width"])
        crop_h = int(plan["crop_height"])
        points = validate_plan(plan)
        if plan.get("mode") != "subject_reframe" or not points:
            return content_fit_filter()
        x = crop_expression(points, "x")
        y = crop_expression(points, "y")
        return f"crop={crop_w}:{crop_h}:x='{x}':y='{y}',scale=1080:1920"
    except (KeyError, TypeError, ValueError, ClipError):
        return content_fit_filter()


def verify_output(path, requested_duration):
    metadata = probe_media(path)
    video_streams = [
        stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"
    ]
    if not video_streams:
        raise ClipError("Output verification failed: no video stream")
    video = video_streams[0]
    if video.get("width") != EXPECTED_WIDTH or video.get("height") != EXPECTED_HEIGHT:
        raise ClipError(
            "Output verification failed: expected 1080x1920, "
            f"got {video.get('width')}x{video.get('height')}"
        )
    actual_duration = media_duration(metadata)
    if abs(actual_duration - requested_duration) > TIMESTAMP_TOLERANCE:
        raise ClipError(
            "Output verification failed: expected duration "
            f"about {requested_duration:g}s, got {actual_duration:.3f}s"
        )


def main():
    args = parse_args()
    try:
        if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
            raise ClipError("Both ffmpeg and ffprobe must be available on PATH")
        if not args.input.is_file():
            raise ClipError(f"Input file does not exist: {args.input}")
        input_metadata = probe_media(args.input)
        input_duration = media_duration(input_metadata)
        validate_args(args, input_duration)
        create_clip(args)
        verify_output(args.output, args.duration)
    except ClipError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Created {args.output} ({EXPECTED_WIDTH}x{EXPECTED_HEIGHT}, "
        f"{args.duration:g}s requested)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
