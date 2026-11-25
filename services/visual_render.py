"""FFmpeg rendering for the supported Visual Studio V1 adjustments."""
import os, re, subprocess
from pathlib import Path
from core.clip_video import ClipError
from core.visual_settings import validate_visual_settings

def render_visual(source, output, settings, duration=None, watermark_root=None):
    checked=validate_visual_settings(settings)
    filters=[]; eq=f"eq=brightness={checked['brightness']}:contrast={checked['contrast']}:saturation={checked['saturation']}"
    filters.append(eq)
    if checked["grayscale"]: filters.append(f"hue=s={1-checked['grayscale']}")
    if checked["sepia"]: filters.append("colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131")
    if checked["sharpen"]: filters.append(f"unsharp=5:5:{checked['sharpen']*2:.3f}:5:5:0")
    watermark=checked["watermark"]
    command=["ffmpeg","-hide_banner","-loglevel","error","-y","-i",str(Path(source).resolve())]
    graph="[0:v]"+",".join(filters)+"[v0]"; video_label="[v0]"
    image = watermark.get("image") if isinstance(watermark.get("image"), dict) else None
    image_path = Path(watermark_root, str(image.get("relative_path"))) if image and watermark_root and image.get("relative_path") else None
    if watermark.get("enabled") and image_path and image_path.is_file():
        command += ["-i", str(image_path.resolve())]
        positions={"top_left":("20","20"),"top_right":("W-w-20","20"),"bottom_left":("20","H-h-20"),"bottom_right":("W-w-20","H-h-20"),"center":("(W-w)/2","(H-h)/2")}; x,y=positions[watermark["position"]]
        graph += f";[1:v]format=rgba,colorchannelmixer=aa={watermark['opacity']:.3f},scale=iw*{watermark['scale']:.3f}:-1[wm];[v0][wm]overlay={x}:{y}:shortest=1[vout]"; video_label="[vout]"
    elif watermark.get("enabled") and watermark.get("text"):
        safe=watermark["text"].replace("\\","\\\\").replace(":","\\:").replace("'","\\'")
        positions={"top_left":("20","20"),"top_right":("w-tw-20","20"),"bottom_left":("20","h-th-20"),"bottom_right":("w-tw-20","h-th-20"),"center":("(w-tw)/2","(h-th)/2")}; x,y=positions[watermark["position"]]
        font = os.environ.get("CLIPPING_STUDIO_FONT") or next((candidate for candidate in ("C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf") if Path(candidate).is_file()), None)
        escaped_font = font.replace(":", "\\:") if font else ""
        font_option = f":fontfile='{escaped_font}'" if font else ""
        graph += f";[v0]drawtext=text='{safe}'{font_option}:x={x}:y={y}:fontsize={int(32*watermark['scale'])}:fontcolor=white@{watermark['opacity']:.3f}:box=1:boxcolor=black@0.35[vout]"; video_label="[vout]"
    elif not watermark.get("enabled"): graph += ";[v0]null[vout]"; video_label="[vout]"
    command += ["-filter_complex",graph,"-map",video_label,"-map","0:a?","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart"]
    if duration is not None: command += ["-t",f"{float(duration):.3f}"]
    command += [str(Path(output).resolve())]
    result=subprocess.run(command,capture_output=True,text=True,check=False)
    if result.returncode: raise ClipError(result.stderr.strip() or "Visual render failed")
    return Path(output), checked
