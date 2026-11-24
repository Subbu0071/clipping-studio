"""Validated, non-destructive audio processing for Audio Studio."""
import subprocess
from pathlib import Path

from core.clip_video import ClipError


def validate_audio_settings(value, duration):
    value = value or {}
    volume = float(value.get("volume", 1.0))
    fade_in = float(value.get("fade_in", 0.0))
    fade_out = float(value.get("fade_out", 0.0))
    if not 0 <= volume <= 2: raise ClipError("Audio volume must be between 0 and 2")
    if not 0 <= fade_in <= duration or not 0 <= fade_out <= duration: raise ClipError("Audio fades must be within the asset duration")
    return {"volume": round(volume, 3), "muted": bool(value.get("muted", False)), "fade_in": round(fade_in, 3), "fade_out": round(fade_out, 3)}


def render_audio(source, output, settings, duration):
    checked = validate_audio_settings(settings, duration)
    filters = []
    if checked["muted"]: filters.append("volume=0")
    else: filters.append(f"volume={checked['volume']}")
    if checked["fade_in"]: filters.append(f"afade=t=in:st=0:d={checked['fade_in']}")
    if checked["fade_out"]: filters.append(f"afade=t=out:st={max(0, duration - checked['fade_out'])}:d={checked['fade_out']}")
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(Path(source).resolve()), "-c:v", "copy", "-af", ",".join(filters), "-c:a", "aac", "-movflags", "+faststart", str(Path(output).resolve())]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode: raise ClipError(result.stderr.strip() or "Audio render failed")
    return Path(output), checked
