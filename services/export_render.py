"""Deterministic combined V1 export pipeline."""
import shutil, subprocess, tempfile
from pathlib import Path
from core.clip_video import ClipError, media_duration, probe_media
from core.layout_settings import validate_layout_settings
from storage.editing_state import project_segments_to_trim, validate_audio_state
from services.layout_render import render_layout
from services.visual_render import render_visual
from services.audio_render import render_multitrack
from services.subtitles import write_ass, burn_subtitles

def _trim(source, output, start, end):
    result=subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y","-ss",f"{start:.3f}","-i",str(source),"-t",f"{end-start:.3f}","-map","0:v:0","-map","0:a?","-c:v","libx264","-c:a","aac","-pix_fmt","yuv420p","-movflags","+faststart",str(output)],capture_output=True,text=True,check=False)
    if result.returncode: raise ClipError(result.stderr.strip() or "Trim stage failed")

def render_combined(source, output, state, duration, clip_width, clip_height, audio_assets, include, watermark_root=None):
    trim=state.get("trim") or {"start":0,"end":duration}; start=float(trim.get("start",0)); end=float(trim.get("end",duration))
    if start<0 or end<=start or end>float(duration)+.001: raise ClipError("Saved trim interval is invalid")
    work=Path(tempfile.mkdtemp(prefix="combined-export-")); current=work/"01-trim.mp4"; _trim(Path(source),current,start,end); current_duration=end-start
    try:
        if include.get("layout") and state.get("layout"):
            nxt=work/"02-layout.mp4"; render_layout(current,nxt,state["layout"],clip_width,clip_height); current=nxt
        if include.get("visual") and state.get("visual"):
            nxt=work/"03-visual.mp4"; render_visual(current,nxt,state["visual"],current_duration,watermark_root=watermark_root); current=nxt
        if include.get("subtitles") and (state.get("captions") or {}).get("segments"):
            captions=project_segments_to_trim((state.get("captions") or {}).get("segments",[]),start,end); ass=work/"04-captions.ass"; write_ass(captions,ass,(state.get("captions") or {}).get("style")); nxt=work/"04-subtitles.mp4"; burn_subtitles(current,ass,nxt); current=nxt
        if include.get("audio") and state.get("audio"):
            audio=validate_audio_state(state["audio"],duration); projected={**audio,"tracks":[]}
            for track in audio["tracks"]:
                copied={**track,"segments":[]}
                for segment in track.get("segments",[]):
                    left=max(float(segment["timeline_start"]),start); right=min(float(segment["timeline_end"]),end)
                    if right<=left: continue
                    copied["segments"].append({**segment,"timeline_start":left-start,"timeline_end":right-start})
                projected["tracks"].append(copied)
            nxt=work/"05-audio.mp4"; render_multitrack(current,nxt,projected,current_duration,audio_assets); current=nxt
        shutil.copy2(current,output)
        return Path(output), {"trim":{"start":start,"end":end,"duration":current_duration},"included":include,"source_duration":duration}
    finally:
        shutil.rmtree(work,ignore_errors=True)
