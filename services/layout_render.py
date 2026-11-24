"""Safe FFmpeg rendering for Layout Studio's basic canvas modes."""
import re
import subprocess
from pathlib import Path

from core.clip_video import ClipError
from core.layout_settings import validate_layout_settings

_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

def render_layout(source, output, settings, source_width, source_height):
    checked = validate_layout_settings(settings, source_width, source_height)
    width, height = checked["output_width"], checked["output_height"]
    color = checked.get("background_color", "#000000")
    if not _COLOR.fullmatch(color): raise ClipError("Background color must be a six-digit hex value")
    mode = checked["framing"]
    if mode == "fill":
        video = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    elif mode == "manual":
        # Manual coordinates are normalized around the centered source rectangle.
        # FFmpeg's overlay crops safely when the scaled source exceeds the canvas.
        scale = checked["scale"]; px = checked["position_x"]; py = checked["position_y"]
        video = (f"color=c={color}:s={width}x{height}:r=30[bg];"
                 f"[0:v]scale=iw*{scale}:ih*{scale}[fg];"
                 f"[bg][fg]overlay=x=(W-w)/2+({px})*(W-w)/2:"
                 f"y=(H-h)/2+({py})*(H-h)/2:shortest=1[v]")
        command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(Path(source).resolve()), "-filter_complex", video, "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(Path(output).resolve())]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode: raise ClipError(result.stderr.strip() or "Layout render failed")
        return Path(output), checked
    else:
        video = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={color}"
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(Path(source).resolve()), "-vf", video, "-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(Path(output).resolve())]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode: raise ClipError(result.stderr.strip() or "Layout render failed")
    return Path(output), checked
