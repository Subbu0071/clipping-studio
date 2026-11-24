"""Safe SRT/ASS subtitle generation and optional local FFmpeg burn-in."""
import argparse
import json
import re
import subprocess
import math
import uuid
from pathlib import Path

from core.clip_video import ClipError
from core.semantic_highlights import load_transcript

CAPTION_SCHEMA_VERSION = "captions.v1"
DEFAULT_STYLE = {"font_name": "Arial", "font_size": 42, "primary_color": "#FFFFFF", "outline_color": "#000000", "outline": 3, "shadow": 1, "alignment": 2, "margin_v": 70, "bold": True, "italic": False}
SAFE_FONT = re.compile(r"^[A-Za-z0-9 _-]{1,48}$")
SAFE_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def validate_style(style=None):
    value = dict(DEFAULT_STYLE)
    if style:
        if not isinstance(style, dict):
            raise ClipError("Caption style must be an object")
        value.update(style)
    if not SAFE_FONT.fullmatch(str(value["font_name"])) or not SAFE_HEX.fullmatch(str(value["primary_color"])) or not SAFE_HEX.fullmatch(str(value["outline_color"])):
        raise ClipError("Caption font or color is invalid")
    for key, low, high in (("font_size", 8, 96), ("outline", 0, 8), ("shadow", 0, 8), ("alignment", 1, 9), ("margin_v", 0, 300)):
        try: value[key] = int(value[key])
        except (TypeError, ValueError) as exc: raise ClipError(f"Caption {key} is invalid") from exc
        if not low <= value[key] <= high: raise ClipError(f"Caption {key} is out of range")
    value["bold"] = bool(value["bold"]); value["italic"] = bool(value["italic"])
    return value


def _stamp(seconds, comma=True):
    ms = max(0, int(round(float(seconds) * 1000)))
    hours, ms = divmod(ms, 3600000); minutes, ms = divmod(ms, 60000); secs, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{',' if comma else '.'}{ms:03d}" if comma else f"{hours}:{minutes:02d}:{secs:02d}.{ms // 10:02d}"


def transcript_captions(transcript, clip_start=0, clip_end=None):
    if not isinstance(transcript, dict) or not isinstance(transcript.get("segments"), list): raise ClipError("Transcript has no segments")
    clip_start = float(clip_start); clip_end = float(clip_end) if clip_end is not None else None
    result = []
    for segment in transcript["segments"]:
        text = str(segment.get("text", "")).strip()
        start, end = float(segment["start"]), float(segment["end"])
        if not text or text.upper() == "[BLANK_AUDIO]" or end <= clip_start or (clip_end is not None and start >= clip_end): continue
        start = max(start, clip_start) - clip_start; end = (min(end, clip_end) if clip_end is not None else end) - clip_start
        if end > start: result.append({"index": len(result) + 1, "start": round(start, 3), "end": round(end, 3), "text": text})
    return result


def write_srt(captions, path):
    Path(path).write_text("\n\n".join(f"{c['index']}\n{_stamp(c['start'])} --> {_stamp(c['end'])}\n{c['text']}" for c in captions) + ("\n" if captions else ""), encoding="utf-8")


def write_vtt(captions, path):
    body = "\n\n".join(f"{c['index']}\n{_stamp(c['start'], False)} --> {_stamp(c['end'], False)}\n{c['text']}" for c in captions)
    Path(path).write_text("WEBVTT\n\n" + body + ("\n" if body else ""), encoding="utf-8")


def _ass_color(value):
    value = value.lstrip("#"); return f"&H{value[4:6]}{value[2:4]}{value[0:2]}&"


def write_ass(captions, path, style=None):
    style = validate_style(style)
    header = "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n" + f"Style: Default,{style['font_name']},{style['font_size']},{_ass_color(style['primary_color'])},&H00FFFFFF&,{_ass_color(style['outline_color'])},&H80000000&,{-1 if style['bold'] else 0},{-1 if style['italic'] else 0},1,{style['outline']},{style['shadow']},{style['alignment']},40,40,{style['margin_v']},1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    body = "\n".join(f"Dialogue: 0,{_stamp(c['start'], False)},{_stamp(c['end'], False)},Default,,0,0,0,,{c['text'].replace(chr(10), r'\\N')}" for c in captions)
    Path(path).write_text(header + body + ("\n" if body else ""), encoding="utf-8-sig")

def parse_caption_text(text, duration, fmt="srt"):
    """Parse SRT/WebVTT into validated asset-relative caption segments."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > 2_000_000: raise ClipError("Subtitle file is empty or exceeds 2 MB")
    body = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if fmt == "vtt":
        if not body.startswith("WEBVTT"): raise ClipError("Invalid WebVTT header")
        body = body.split("\n", 1)[1] if "\n" in body else ""
    blocks = re.split(r"\n\s*\n", body.strip()); result=[]; previous=0.0
    for index, block in enumerate(blocks, 1):
        lines=[line for line in block.split("\n") if line.strip()]
        timing=next((line for line in lines if "-->" in line), None)
        if not timing: continue
        left,right=[part.strip().split()[0] for part in timing.split("-->",1)]
        def stamp(value):
            value=value.replace(",", "."); parts=value.split(":")
            if len(parts)==2: parts=["0"]+parts
            return float(parts[0])*3600+float(parts[1])*60+float(parts[2])
        start,end=stamp(left),stamp(right); text_value="\n".join(lines[lines.index(timing)+1:]).strip()
        if not text_value or not math.isfinite(start) or not math.isfinite(end) or start<0 or end<=start or end>float(duration)+.001: raise ClipError(f"Invalid subtitle interval at block {index}")
        if start < previous-.001: raise ClipError("Subtitle segments must be ordered and non-overlapping")
        result.append({"id":uuid.uuid4().hex,"start":round(start,3),"end":round(end,3),"text":text_value,"origin":"imported","coordinate_space":"asset-relative"}); previous=end
    if not result and body.strip(): raise ClipError("No subtitle cues found")
    return result


def burn_subtitles(video, subtitle_file, output):
    subtitle_file = Path(subtitle_file).resolve()
    if subtitle_file.name != subtitle_file.name.replace("'", "") or subtitle_file.parent != Path(output).resolve().parent:
        raise ClipError("Subtitle and output files must share a safe directory")
    path = subtitle_file.name.replace("'", r"\\'")
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(Path(video).resolve()), "-vf", f"subtitles='{path}'", "-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-c:a", "aac", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(Path(output).resolve())]
    result = subprocess.run(command, cwd=str(subtitle_file.parent), capture_output=True, text=True, check=False)
    if result.returncode: raise ClipError(f"Caption burn-in failed: {result.stderr.strip()}")
    return Path(output)


def main():
    parser = argparse.ArgumentParser(description="Export transcript captions")
    parser.add_argument("--video", required=True); parser.add_argument("--transcript", required=True); parser.add_argument("--start", type=float, default=0); parser.add_argument("--end", type=float); parser.add_argument("--output-dir", required=True); parser.add_argument("--basename", default="captions"); parser.add_argument("--format", choices=("srt", "ass", "both"), default="both"); parser.add_argument("--burn", action="store_true")
    args = parser.parse_args(); transcript = load_transcript(args.transcript); captions = transcript_captions(transcript, args.start, args.end); out = Path(args.output_dir); out.mkdir(parents=True, exist_ok=True)
    ass = out / f"{args.basename}.ass"; srt = out / f"{args.basename}.srt"
    if args.format in ("ass", "both"): write_ass(captions, ass)
    if args.format in ("srt", "both"): write_srt(captions, srt)
    if args.burn: burn_subtitles(args.video, ass if ass.exists() else srt, out / f"{args.basename}_captioned.mp4")

if __name__ == "__main__": main()
