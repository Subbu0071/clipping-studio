"""Validated Visual Studio settings."""
import math
from core.clip_video import ClipError

PRESETS = {
    "original": {"brightness": 0, "contrast": 1, "saturation": 1, "warmth": 0, "grayscale": 0, "sepia": 0, "sharpen": 0},
    "cinematic": {"brightness": -0.03, "contrast": 1.12, "saturation": .9, "warmth": .08, "grayscale": 0, "sepia": 0, "sharpen": .2},
    "warm": {"brightness": .02, "contrast": 1.03, "saturation": 1.08, "warmth": .18, "grayscale": 0, "sepia": .05, "sharpen": 0},
    "cool": {"brightness": 0, "contrast": 1.04, "saturation": 1.02, "warmth": -.18, "grayscale": 0, "sepia": 0, "sharpen": 0},
    "vibrant": {"brightness": .01, "contrast": 1.08, "saturation": 1.35, "warmth": .03, "grayscale": 0, "sepia": 0, "sharpen": .15},
    "black_and_white": {"brightness": 0, "contrast": 1.08, "saturation": 0, "warmth": 0, "grayscale": 1, "sepia": 0, "sharpen": 0},
}

def validate_visual_settings(value):
    value = value or {}; preset = str(value.get("preset", "original"))
    if preset not in PRESETS: raise ClipError("Unsupported visual preset")
    def number(key, default, low, high):
        try: result = float(value.get(key, default))
        except (TypeError, ValueError): raise ClipError(f"Visual {key} must be numeric")
        if not math.isfinite(result) or result < low or result > high: raise ClipError(f"Visual {key} is outside supported bounds")
        return round(result, 4)
    watermark = value.get("watermark") or {}; text = str(watermark.get("text", ""))[:200]
    position = str(watermark.get("position", "bottom_right"))
    if position not in {"top_left", "top_right", "bottom_left", "bottom_right", "center"}: raise ClipError("Unsupported watermark position")
    opacity = number("opacity", float(watermark.get("opacity", 0.8)), 0, 1)
    scale = number("watermark_scale", float(watermark.get("scale", 1)), .1, 4)
    image = watermark.get("image") if isinstance(watermark.get("image"), dict) else None
    return {"preset": preset, "brightness": number("brightness", PRESETS[preset]["brightness"], -1, 1), "contrast": number("contrast", PRESETS[preset]["contrast"], 0, 3), "saturation": number("saturation", PRESETS[preset]["saturation"], 0, 3), "warmth": number("warmth", PRESETS[preset]["warmth"], -1, 1), "grayscale": number("grayscale", PRESETS[preset]["grayscale"], 0, 1), "sepia": number("sepia", PRESETS[preset]["sepia"], 0, 1), "sharpen": number("sharpen", PRESETS[preset]["sharpen"], 0, 1), "watermark": {"enabled": bool(watermark.get("enabled", bool(text or image))), "text": text, "position": position, "opacity": opacity, "scale": scale, "image": image}}
