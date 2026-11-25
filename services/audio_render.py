"""Validated, non-destructive multitrack audio rendering for Audio Studio."""
import subprocess
from pathlib import Path

from core.clip_video import ClipError
from storage.editing_state import validate_audio_state


def validate_audio_settings(value, duration):
    value = value or {}
    volume = float(value.get("volume", 1.0)); fade_in = float(value.get("fade_in", 0.0)); fade_out = float(value.get("fade_out", 0.0))
    if not 0 <= volume <= 2: raise ClipError("Audio volume must be between 0 and 2")
    if not 0 <= fade_in <= duration or not 0 <= fade_out <= duration: raise ClipError("Audio fades must be within the asset duration")
    return {"volume": round(volume, 3), "muted": bool(value.get("muted", False)), "fade_in": round(fade_in, 3), "fade_out": round(fade_out, 3)}


def _pan_filter(pan):
    pan = max(-1.0, min(1.0, float(pan)))
    left = 1.0 if pan <= 0 else 1.0 - pan; right = 1.0 if pan >= 0 else 1.0 + pan
    return f"pan=stereo|c0={left:.6f}*FL|c1={right:.6f}*FR"


def render_multitrack(source, output, settings, duration, audio_assets):
    """Render each validated segment, then mix it with explicit non-normalizing gain."""
    try: checked = validate_audio_state(settings, duration)
    except (TypeError, ValueError) as exc: raise ClipError(str(exc)) from exc
    assets = {str(item.get("audio_asset_id")): Path(item["path"]).resolve() for item in (audio_assets or []) if item.get("audio_asset_id") and item.get("path")}
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(Path(source).resolve())]
    input_index = {"source": 0}
    for asset_id, path in assets.items(): command += ["-i", str(path)]; input_index[asset_id] = len(input_index)
    filters=[]; labels=[]; master=0 if checked.get("master_muted") else float(checked.get("master_volume", 1)); original=next((t for t in checked["tracks"] if t.get("category")=="original"), None)
    has_original = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(Path(source).resolve())], capture_output=True, text=True, check=False).stdout.strip()
    if original and not original.get("muted") and has_original:
        filters.append(f"[0:a]aresample=48000,asetpts=PTS-STARTPTS,apad,atrim=duration={float(duration):.3f},volume={float(original.get('volume',1))*master:.6f},{_pan_filter(original.get('pan',0))}[mix0]"); labels.append("[mix0]")
    branch=1
    for track in checked["tracks"]:
        if track.get("category")=="original" or track.get("muted"): continue
        track_gain=float(track.get("volume",1))*master
        for segment in track.get("segments", []):
            idx=input_index.get(str(segment.get("audio_asset_id")))
            if idx is None: raise ClipError(f"Audio asset {segment.get('audio_asset_id')} is unavailable")
            start=float(segment["source_trim_start"]); end=float(segment["source_trim_end"]); length=end-start; fade=[]
            if segment.get("fade_in"): fade.append(f"afade=t=in:st=0:d={float(segment['fade_in']):.3f}")
            if segment.get("fade_out"): fade.append(f"afade=t=out:st={max(0,length-float(segment['fade_out'])):.3f}:d={float(segment['fade_out']):.3f}")
            loop="aloop=loop=-1:size=2147483647," if segment.get("loop") else ""
            delay=max(0,round(float(segment["timeline_start"])*1000)); fade_text=",".join(fade)+"," if fade else ""
            filters.append(f"[{idx}:a]aresample=48000,{loop}atrim=start={start:.3f}:duration={length:.3f},asetpts=PTS-STARTPTS,volume={float(segment.get('gain',1))*track_gain:.6f},{_pan_filter(track.get('pan',0))},{fade_text}adelay={delay}:all=1,apad,atrim=duration={float(duration):.3f}[mix{branch}]"); labels.append(f"[mix{branch}]"); branch+=1
    if labels:
        filters.append("".join(labels)+f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.98,atrim=duration={float(duration):.3f}[mixed]")
    else: filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={float(duration):.3f}[mixed]")
    command += ["-filter_complex", ";".join(filters), "-map", "0:v:0", "-map", "[mixed]", "-t", f"{float(duration):.3f}", "-c:v", "copy", "-c:a", "aac", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(Path(output).resolve())]
    result=subprocess.run(command,capture_output=True,text=True,check=False)
    if result.returncode: raise ClipError(result.stderr.strip() or "Multitrack audio render failed")
    return Path(output), checked


def render_audio(source, output, settings, duration):
    checked=validate_audio_settings(settings,duration)
    state={"tracks":[{"category":"original","name":"Original Audio","volume":checked["volume"],"muted":checked["muted"],"pan":0,"locked":True,"segments":[]}],"master_volume":1,"master_muted":False}
    return render_multitrack(source,output,state,duration,[])
