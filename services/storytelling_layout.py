"""Validated geometry and rendering settings for content-preserving story layouts."""
import math
import os
from pathlib import Path

from core.clip_video import ClipError

WIDTH, HEIGHT = 1080, 1920
PRESETS = {
    "cinematic_dark": {"background": "#090b12", "background2": "#161b2b", "gradient": "vertical", "title_color": "#ffffff", "hook_color": "#ffffff", "branding_color": "#c8cce0"},
    "midnight_blue": {"background": "#07152f", "background2": "#122d58", "gradient": "vertical", "title_color": "#ffffff", "hook_color": "#ffffff", "branding_color": "#b9d2ff"},
    "minimal_black": {"background": "#000000", "background2": "#000000", "gradient": "vertical", "title_color": "#ffffff", "hook_color": "#ffffff", "branding_color": "#ffffff"},
    "editorial_light": {"background": "#f4f1ea", "background2": "#ffffff", "gradient": "vertical", "title_color": "#171717", "hook_color": "#171717", "branding_color": "#333333"},
    "custom": {},
}


def _text(value, field, limit=240):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise ClipError(f"Storytelling {field} is invalid")
    return value


def _finite(value, field, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ClipError(f"Storytelling {field} is invalid") from exc
    if not math.isfinite(number) or number < low or number > high:
        raise ClipError(f"Storytelling {field} is outside supported bounds")
    return round(number, 3)


def validate_storytelling_settings(value, source_width, source_height):
    if not isinstance(value, dict):
        raise ClipError("Storytelling settings must be an object")
    try:
        sw, sh = int(source_width), int(source_height)
    except (TypeError, ValueError) as exc:
        raise ClipError("Storytelling source dimensions are invalid") from exc
    if sw <= 0 or sh <= 0:
        raise ClipError("Storytelling source dimensions are invalid")
    preset = str(value.get("preset", "cinematic_dark"))
    if preset not in PRESETS:
        raise ClipError("Unsupported storytelling preset")
    background = str(value.get("background", PRESETS[preset].get("background", "#090b12")))
    background2 = str(value.get("background2", PRESETS[preset].get("background2", background)))
    for color in (background, background2):
        if not (len(color) == 7 and color.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in color[1:])):
            raise ClipError("Storytelling background colors must be hexadecimal")
    gradient = str(value.get("gradient", PRESETS[preset].get("gradient", "vertical")))
    if gradient not in {"vertical", "horizontal"}:
        raise ClipError("Unsupported storytelling gradient direction")
    title = value.get("title") or {}
    hook = value.get("hook") or {}
    branding = value.get("branding") or {}
    if not isinstance(title, dict) or not isinstance(hook, dict) or not isinstance(branding, dict):
        raise ClipError("Storytelling text settings must be objects")
    title_font = _text(title.get("font", "Arial"), "title font", 80)
    hook_font = _text(hook.get("font", "Arial"), "hook font", 80)
    branding_font = _text(branding.get("font", "Arial"), "branding font", 80)
    title_text = _text(title.get("text", ""), "title text")
    hook_text = _text(hook.get("text", ""), "hook text")
    branding_text = _text(branding.get("text", ""), "branding text", 120)
    aspect = sw / sh
    video_w = min(1000, WIDTH - 80)
    video_h = min(1180, max(420, round(video_w / aspect)))
    if video_h > 1280:
        video_h = 1280
        video_w = round(video_h * aspect)
    video_x = (WIDTH - video_w) // 2
    top = max(80, (HEIGHT - video_h) // 2 - 30)
    bottom = top + video_h
    checked = {
        "preset": preset, "background": background, "background2": background2, "gradient": gradient,
        "video": {"x": video_x, "y": top, "width": video_w, "height": video_h},
        "title": {"enabled": bool(title.get("enabled", True)), "text": title_text, "font": title_font, "size": int(_finite(title.get("size", 34), "title size", 12, 96)), "color": str(title.get("color", PRESETS[preset].get("title_color", "#ffffff"))), "align": str(title.get("align", "center"))},
        "hook": {"enabled": bool(hook.get("enabled", True)), "text": hook_text, "font": hook_font, "size": int(_finite(hook.get("size", 58), "hook size", 16, 110)), "color": str(hook.get("color", PRESETS[preset].get("hook_color", "#ffffff"))), "align": str(hook.get("align", "center")), "position": _finite(hook.get("position", 0.5), "hook position", 0, 1)},
        "branding": {"enabled": bool(branding.get("enabled", False)), "text": branding_text, "font": branding_font, "size": int(_finite(branding.get("size", 26), "branding size", 10, 64)), "color": str(branding.get("color", PRESETS[preset].get("branding_color", "#ffffff"))), "position": str(branding.get("position", "bottom_right")), "opacity": _finite(branding.get("opacity", 0.8), "branding opacity", 0, 1)},
    }
    if checked["title"]["align"] not in {"left", "center", "right"} or checked["hook"]["align"] not in {"left", "center", "right"}:
        raise ClipError("Storytelling text alignment is invalid")
    if checked["branding"]["position"] not in {"bottom_left", "bottom_right", "top_left", "top_right"}:
        raise ClipError("Storytelling branding position is invalid")
    return checked


def _escape_drawtext(value):
    return str(value).replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:").replace(",", "\\,").replace("[", "\\[").replace("]", "\\]").replace("%", "\\%")


def _align_x(align, width, margin=48):
    return str(margin) if align == "left" else f"(1080-{width}-{margin})" if align == "right" else f"(1080-{width})/2"


def _fontfile():
    candidates = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf", Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
    return next((str(path).replace("\\", "/") for path in candidates if path.is_file()), None)


def storytelling_filter(settings):
    """Return a deterministic filter graph preserving the entire foreground frame."""
    s = validate_storytelling_settings(settings, settings["source_width"], settings["source_height"]) if "source_width" in settings else settings
    v = s["video"]
    bg = f"color=c={s['background']}:s={WIDTH}x{HEIGHT}:r=30[base]"
    fontfile = _fontfile()
    font_option = f":fontfile='{_escape_drawtext(fontfile)}'" if fontfile else ""
    if s["background"] != s["background2"]:
        direction = "x0=0:y0=0:x1=0:y1=1920" if s["gradient"] == "vertical" else "x0=0:y0=0:x1=1080:y1=0"
        axis = "Y/H" if s["gradient"] == "vertical" else "X/W"
        bg = f"color=c={s['background']}:s={WIDTH}x{HEIGHT}:r=30[base];color=c={s['background2']}:s={WIDTH}x{HEIGHT}:r=30[base2];[base][base2]blend=all_expr='A*(1-{axis})+B*{axis}'[gradient]"
        base = "gradient"
    else:
        base = "base"
    graph = f"[0:v]scale={v['width']}:{v['height']}:force_original_aspect_ratio=decrease,pad={v['width']}:{v['height']}:(ow-iw)/2:(oh-ih)/2:black[fg];[{base}][fg]overlay={v['x']}:{v['y']}[story]"
    for key, y, width in (("title", 52, WIDTH), ("hook", round(v["y"] * 0.45), WIDTH)):
        item = s[key]
        if item["enabled"] and item["text"]:
            x = _align_x(item["align"], width)
            graph += f";[story]drawtext=text='{_escape_drawtext(item['text'])}':font='{_escape_drawtext(item['font'])}':fontsize={item['size']}:fontcolor={item['color']}:x={x}:y={y}:line_spacing=8:enable='between(t,0,999999)'[{key}]"
            graph = graph.replace("[story]drawtext", f"[story]drawtext" if key == "title" else f"[title]drawtext")
            if key == "title": graph = graph.replace("[title]", "[story]")
    # Rebuild text stages without relying on label replacement complexity.
    graph = f"[0:v]scale={v['width']}:{v['height']}:force_original_aspect_ratio=decrease,pad={v['width']}:{v['height']}:(ow-iw)/2:(oh-ih)/2:black[fg];[{base}][fg]overlay={v['x']}:{v['y']}[s0]"
    current = "s0"
    for key, y in (("title", 52), ("hook", round(v["y"] * 0.45))):
        item = s[key]
        if item["enabled"] and item["text"]:
            out = f"s{key}"
            graph += f";[{current}]drawtext=text='{_escape_drawtext(item['text'])}'{font_option}:fontsize={item['size']}:fontcolor={item['color']}:x={_align_x(item['align'], WIDTH)}:y={y}:line_spacing=8[{out}]"
            current = out
    item = s["branding"]
    if item["enabled"] and item["text"]:
        x = 48 if item["position"].endswith("left") else "w-tw-48"
        graph += f";[{current}]drawtext=text='{_escape_drawtext(item['text'])}'{font_option}:fontsize={item['size']}:fontcolor={item['color']}@{item['opacity']}:x={x}:y=h-th-42[sbranding]"
        current = "sbranding"
    return f"{bg};{graph};[{current}]format=yuv420p[storyout]"
