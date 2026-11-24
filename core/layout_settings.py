"""Validated, asset-scoped Layout Studio settings and preview geometry."""
import math

from core.clip_video import ClipError

ASPECTS = {
    "original": None,
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}
FRAMING = {"fit", "fill", "manual"}
BACKGROUNDS = {"black", "solid", "blur"}

def validate_layout_settings(value, source_width=None, source_height=None):
    if not isinstance(value, dict): raise ClipError("Layout settings must be an object")
    aspect = str(value.get("aspect_ratio", "original")); framing = str(value.get("framing", "fit")); background = str(value.get("background", "black"))
    if aspect not in ASPECTS: raise ClipError("Unsupported output aspect ratio")
    if framing not in FRAMING: raise ClipError("Unsupported framing mode")
    if background not in BACKGROUNDS: raise ClipError("Unsupported background mode")
    scale = float(value.get("scale", 1)); x = float(value.get("position_x", 0)); y = float(value.get("position_y", 0))
    if not all(math.isfinite(v) for v in (scale, x, y)) or not .1 <= scale <= 4 or not -1 <= x <= 1 or not -1 <= y <= 1: raise ClipError("Layout scale and position are outside supported bounds")
    dims = ASPECTS[aspect]
    if dims is None:
        if not source_width or not source_height: raise ClipError("Original aspect ratio requires media dimensions")
        dims = (int(source_width), int(source_height))
    if dims[0] % 2 or dims[1] % 2 or dims[0] > 3840 or dims[1] > 3840: raise ClipError("Output dimensions must be even and encoder-safe")
    return {"aspect_ratio": aspect, "output_width": dims[0], "output_height": dims[1], "framing": framing, "scale": round(scale, 4), "position_x": round(x, 4), "position_y": round(y, 4), "background": background, "background_color": str(value.get("background_color", "#000000"))}

def fitted_rect(source_width, source_height, stage_width, stage_height):
    if min(float(source_width), float(source_height), float(stage_width), float(stage_height)) <= 0: raise ClipError("Invalid preview geometry")
    scale = min(float(stage_width) / float(source_width), float(stage_height) / float(source_height))
    width, height = float(source_width) * scale, float(source_height) * scale
    return {"width": width, "height": height, "left": (float(stage_width) - width) / 2, "top": (float(stage_height) - height) / 2, "scale": scale}
