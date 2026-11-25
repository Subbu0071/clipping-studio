"""Versioned, non-destructive editing state layered over existing job.v1 data."""
import copy
import math
import uuid
from datetime import datetime, timezone

SCHEMA_VERSION = "editing-state.v1"

def utc_now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def _number(value, name, minimum=None):
    try: result = float(value)
    except (TypeError, ValueError): raise ValueError(f"{name} must be a number")
    if minimum is not None and result < minimum: raise ValueError(f"{name} must be at least {minimum}")
    return round(result, 3)

def source_identity(job, clip):
    return {"project_id": str(job.get("project_id") or job.get("id")), "clip_id": str(clip.get("clip_id") or f"clip:{job.get('id')}:{clip.get('filename')}"), "canonical_original_source": str(clip.get("source_filename") or clip.get("filename") or ""), "original_generated_clip": str(clip.get("filename") or "")}

def initialize(job, clip):
    identity = source_identity(job, clip); start = _number(clip.get("start", 0), "start", 0); duration = _number(clip.get("duration", 0), "duration", 0)
    state = copy.deepcopy(job.get("editing_state") or {}); state.setdefault("schema_version", SCHEMA_VERSION); state.setdefault("project_id", identity["project_id"]); state.setdefault("clip_states", {})
    state["clip_states"].setdefault(identity["clip_id"], {**identity, "original_source_relative": {"start": start, "end": round(start + duration, 3)}, "trim_coordinate_space": "asset-relative", "trim": {"start": 0, "end": duration}, "captions": {"segments": copy.deepcopy(clip.get("caption_segments") or []), "style": copy.deepcopy(clip.get("caption_style") or {})}, "layout": {}, "audio": {}, "visual": {}, "rights": {"status": "Unverified", "commercial_use": False, "modification": False, "attribution_required": False}, "publishing": {}, "export_history": [], "revision": 0})
    state.setdefault("updated_at", utc_now()); return state

def update_clip(state, clip_id, changes, duration):
    if not isinstance(changes, dict): raise ValueError("changes must be an object")
    result = copy.deepcopy(state); entry = result.get("clip_states", {}).get(clip_id)
    if not entry: raise ValueError("Unknown clip identifier")
    trim = changes.get("trim")
    if trim is not None:
        start = _number(trim.get("start"), "trim.start", 0); end = _number(trim.get("end"), "trim.end", 0)
        if end <= start or end > _number(duration, "duration", 0) + .001: raise ValueError("Trim boundaries must be ordered and within the original clip")
        entry["trim"] = {"start": start, "end": end}
    for key in ("captions", "layout", "audio", "visual", "rights", "publishing"):
        if key in changes:
            if not isinstance(changes[key], dict): raise ValueError(f"{key} must be an object")
            value = copy.deepcopy(changes[key])
            if key == "captions" and "segments" in value:
                value["segments"] = validate_segments(value["segments"], duration, value.get("coordinate_space", entry.get("captions", {}).get("coordinate_space", "asset-relative")))
            entry[key] = {**entry.get(key, {}), **value}
    entry["revision"] = int(entry.get("revision", 0)) + 1; result["updated_at"] = utc_now(); return result

def time_coordinates(source_start, original_start, trimmed_start, value):
    source = _number(source_start, "source_start", 0) + _number(value, "value", 0); original = source - _number(original_start, "original_start", 0); trimmed = original - _number(trimmed_start, "trimmed_start", 0)
    return {"source_relative": round(source, 3), "original_clip_relative": round(original, 3), "trimmed_output_relative": round(trimmed, 3)}

def validate_segments(segments, duration, coordinate_space="asset-relative"):
    if not isinstance(segments, list): raise ValueError("captions.segments must be an array")
    normalized=[]; previous=0.0; limit=_number(duration, "duration", 0)
    for item in segments:
        if not isinstance(item, dict): raise ValueError("Each subtitle segment must be an object")
        text=str(item.get("text", "")).strip(); start=_number(item.get("start"), "subtitle.start", 0); end=_number(item.get("end"), "subtitle.end", 0)
        if not text: raise ValueError("Subtitle text cannot be empty")
        if not math.isfinite(start) or not math.isfinite(end) or end <= start or end > limit + .001: raise ValueError("Subtitle timing is outside the media duration")
        if start < previous - .001: raise ValueError("Subtitle segments must be ordered and non-overlapping")
        normalized.append({"id": str(item.get("id") or uuid.uuid4().hex), "start": start, "end": end, "text": text, "coordinate_space": coordinate_space, "origin": str(item.get("origin") or "manual")}); previous=end
    return normalized

def project_segments_to_trim(segments, trim_start, trim_end):
    """Return a non-destructive trimmed-output projection of asset-relative captions."""
    start = _number(trim_start, "trim_start", 0); end = _number(trim_end, "trim_end", 0)
    if end <= start: raise ValueError("Trim boundaries must be ordered")
    projected = []
    for item in segments or []:
        left = max(float(item["start"]), start); right = min(float(item["end"]), end)
        if right <= left: continue
        projected.append({**item, "start": round(left - start, 3), "end": round(right - start, 3), "coordinate_space": "trimmed-output-relative"})
    return projected

def validate_audio_state(value, duration, max_tracks=4):
    value = copy.deepcopy(value or {})
    tracks = value.get("tracks") or []
    if not isinstance(tracks, list) or len(tracks) > max_tracks: raise ValueError(f"Audio supports at most {max_tracks} tracks")
    defaults = [
            {"track_id": uuid.uuid4().hex, "name": "Original Audio", "category": "original", "order": 0, "volume": 1, "pan": 0, "muted": False, "locked": True, "segments": []},
            {"track_id": uuid.uuid4().hex, "name": "Background Music", "category": "music", "order": 1, "volume": .25, "pan": 0, "muted": False, "locked": False, "segments": []},
            {"track_id": uuid.uuid4().hex, "name": "Voiceover", "category": "voiceover", "order": 2, "volume": 1, "pan": 0, "muted": False, "locked": False, "segments": []},
            {"track_id": uuid.uuid4().hex, "name": "Sound Effects", "category": "sfx", "order": 3, "volume": .8, "pan": 0, "muted": False, "locked": False, "segments": []},
        ]
    if not tracks:
        tracks = defaults
    elif len(tracks) < 4:
        existing_categories = {str(track.get("category") or "") for track in tracks if isinstance(track, dict)}
        tracks = list(tracks) + [track for track in defaults if track["category"] not in existing_categories][:4-len(tracks)]
    normalized = []
    for track in tracks:
        if not isinstance(track, dict): raise ValueError("Audio tracks must be objects")
        volume = _number(track.get("volume", 1), "track.volume", 0)
        if volume > 2: raise ValueError("Track volume must be at most 2")
        segments = []
        previous_end = -1.0
        for segment in track.get("segments") or []:
            if not isinstance(segment, dict): raise ValueError("Audio segments must be objects")
            start = _number(segment.get("timeline_start", 0), "segment.timeline_start", 0); end = _number(segment.get("timeline_end", start), "segment.timeline_end", 0)
            source_start = _number(segment.get("source_trim_start", 0), "segment.source_trim_start", 0); source_end = _number(segment.get("source_trim_end", end - start), "segment.source_trim_end", 0)
            if not all(math.isfinite(number) for number in (start, end, source_start, source_end)): raise ValueError("Audio segment timing must be finite")
            if end <= start or end > float(duration) + .001 or source_end <= source_start: raise ValueError("Audio segment timing is invalid")
            if start < previous_end - .001: raise ValueError("Audio segments on one track cannot overlap")
            if str(track.get("category") or "") != "original" and not segment.get("audio_asset_id"): raise ValueError("Imported audio segments require an audio asset")
            fade_in = _number(segment.get("fade_in", 0), "segment.fade_in", 0); fade_out = _number(segment.get("fade_out", 0), "segment.fade_out", 0)
            if fade_in > source_end - source_start or fade_out > source_end - source_start: raise ValueError("Audio fades must fit inside the source trim")
            previous_end = end
            segments.append({**segment, "segment_id": str(segment.get("segment_id") or uuid.uuid4().hex), "timeline_start": start, "timeline_end": end, "source_trim_start": source_start, "source_trim_end": source_end, "gain": _number(segment.get("gain", 1), "segment.gain", 0), "fade_in": fade_in, "fade_out": fade_out, "loop": bool(segment.get("loop", False))})
        normalized.append({**track, "track_id": str(track.get("track_id") or uuid.uuid4().hex), "name": str(track.get("name") or "Audio"), "category": str(track.get("category") or "other"), "order": int(track.get("order", len(normalized))), "volume": volume, "muted": bool(track.get("muted", False)), "pan": max(-1, min(1, float(track.get("pan", 0)))), "locked": bool(track.get("locked", False)), "segments": segments})
    master = float(value.get("master_volume", 1))
    if not math.isfinite(master): raise ValueError("Master volume must be finite")
    return {**value, "tracks": normalized, "master_volume": min(2, max(0, master)), "master_muted": bool(value.get("master_muted", False)), "peak_protection": bool(value.get("peak_protection", True))}
