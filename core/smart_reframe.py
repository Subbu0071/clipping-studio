"""CPU-bounded visual subject reframing with an optional OpenCV face detector.

No detector is bundled or installed by this module.  When OpenCV is absent the
plan is explicitly a conservative center fallback; it never claims a subject
was found or identifies an active speaker.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from core.clip_video import ClipError, probe_media

TARGET_RATIO = 9 / 16
DEFAULT_SAMPLE_FPS = 1.0
MAX_SAMPLES = 90
MAX_HOLD_SAMPLES = 2
MAX_ANALYSIS_EDGE = 480
MAX_TRACK_MISSES = 2


@dataclass(frozen=True)
class CropPoint:
    time: float
    x: int
    y: int
    confidence: float


def crop_geometry(width, height):
    """Return the largest centered 9:16 crop that fits the source."""
    if width <= 0 or height <= 0:
        raise ClipError("Smart Reframe requires positive source dimensions")
    if width / height > TARGET_RATIO:
        crop_h = height
        crop_w = int(math.floor(height * TARGET_RATIO))
    else:
        crop_w = width
        crop_h = int(math.floor(width / TARGET_RATIO))
    crop_w -= crop_w % 2
    crop_h -= crop_h % 2
    if crop_w <= 0 or crop_h <= 0:
        raise ClipError("Smart Reframe could not derive a valid crop rectangle")
    return crop_w, crop_h


def clamp_crop(x, y, crop_w, crop_h, width, height):
    if crop_w <= 0 or crop_h <= 0 or crop_w > width or crop_h > height:
        raise ClipError("Smart Reframe crop rectangle is outside the source frame")
    return (int(max(0, min(width - crop_w, x))), int(max(0, min(height - crop_h, y))))


def choose_subject(detections, previous=None):
    """Prefer a large, temporally consistent face without claiming identity."""
    if not detections:
        return None
    def score(box):
        x, y, w, h = box
        value = w * h
        if previous:
            px, py, pw, ph = previous
            distance = math.hypot((x + w / 2) - (px + pw / 2), (y + h / 2) - (py + ph / 2))
            value -= distance * max(1, (w * h + pw * ph) / 80)
        return value
    return max(detections, key=score)


def valid_detections(detections, width, height):
    """Normalize detector boxes and discard invalid/out-of-frame results."""
    checked = []
    for box in detections:
        try:
            x, y, box_width, box_height = (int(value) for value in box)
        except (TypeError, ValueError):
            continue
        if box_width <= 0 or box_height <= 0 or x < 0 or y < 0:
            continue
        if x + box_width > width or y + box_height > height:
            continue
        checked.append((x, y, box_width, box_height))
    return checked


def box_iou(left, right):
    """Intersection-over-union for two validated ``(x, y, w, h)`` boxes."""
    lx, ly, lw, lh = left
    rx, ry, rw, rh = right
    overlap_w = max(0, min(lx + lw, rx + rw) - max(lx, rx))
    overlap_h = max(0, min(ly + lh, ry + rh) - max(ly, ry))
    union = lw * lh + rw * rh - overlap_w * overlap_h
    return (overlap_w * overlap_h / union) if union else 0.0


def _association_score(track_box, detection, diagonal):
    """Return a conservative temporal-association score, or ``None``.

    Haar detections have no identity embedding.  This intentionally uses only
    local geometry, rejects large jumps/size changes, and never calls a track
    an identified person.
    """
    tx, ty, tw, th = track_box
    x, y, w, h = detection
    distance = math.hypot((x + w / 2) - (tx + tw / 2), (y + h / 2) - (ty + th / 2))
    ratio = max(w * h, tw * th) / max(1, min(w * h, tw * th))
    overlap = box_iou(track_box, detection)
    if ratio > 3.0 or (overlap < 0.03 and distance > diagonal * 0.22):
        return None
    return overlap * 2.0 - distance / max(1.0, diagonal) - 0.12 * math.log(ratio)


def associate_face_tracks(tracks, detections, frame_width, frame_height, next_track_id=1):
    """Associate face boxes with temporary clip-local tracks.

    Returned tracks are plain dictionaries so they can be persisted or tested
    without an OpenCV dependency.  A scene cut should pass an empty track list
    to deliberately reset identity assumptions.
    """
    detections = valid_detections(detections, frame_width, frame_height)
    diagonal = math.hypot(frame_width, frame_height)
    candidates = []
    for track_index, track in enumerate(tracks):
        if track.get("misses", 0) > MAX_TRACK_MISSES:
            continue
        for detection_index, detection in enumerate(detections):
            score = _association_score(track["box"], detection, diagonal)
            if score is not None:
                candidates.append((score, track_index, detection_index))
    used_tracks, used_detections = set(), set()
    matched = {}
    for _score, track_index, detection_index in sorted(candidates, reverse=True):
        if track_index in used_tracks or detection_index in used_detections:
            continue
        used_tracks.add(track_index)
        used_detections.add(detection_index)
        matched[track_index] = detections[detection_index]

    updated = []
    for index, track in enumerate(tracks):
        copy = dict(track)
        if index in matched:
            copy["box"] = matched[index]
            copy["hits"] = int(copy.get("hits", 0)) + 1
            copy["misses"] = 0
        else:
            copy["misses"] = int(copy.get("misses", 0)) + 1
        if copy["misses"] <= MAX_TRACK_MISSES:
            updated.append(copy)
    for index, detection in enumerate(detections):
        if index not in used_detections:
            updated.append({"id": next_track_id, "box": detection, "hits": 1, "misses": 0})
            next_track_id += 1
    return updated, next_track_id


def select_primary_track(tracks, previous_track_id=None):
    """Select a stable visual subject track, not an active speaker."""
    visible = [track for track in tracks if track.get("misses", 0) == 0]
    held_prior = next((track for track in tracks if track["id"] == previous_track_id and track.get("misses", 0) <= MAX_TRACK_MISSES), None)
    if not visible:
        return held_prior
    if held_prior is not None and held_prior.get("misses", 0) > 0:
        return held_prior
    def score(track):
        _x, _y, width, height = track["box"]
        return width * height + int(track.get("hits", 0)) * 250
    best = max(visible, key=lambda track: (score(track), -int(track["id"])))
    prior = held_prior if held_prior and held_prior.get("misses", 0) == 0 else None
    # Hysteresis avoids hopping to a slightly larger nearby face each sample.
    if prior is not None and score(best) < score(prior) * 1.35:
        return prior
    return best


def speech_activity_evidence(input_path):
    """Report only evidence this dependency set can justify.

    FFmpeg loudness statistics and a Haar face detector do not distinguish
    speech from music/noise or identify which visible face speaks.  This
    explicit result prevents an audio level from being misrepresented as VAD.
    """
    streams = probe_media(input_path).get("streams", [])
    if not any(stream.get("codec_type") == "audio" for stream in streams):
        return {"available": False, "reason": "No audio stream is available for speech analysis"}
    return {
        "available": False,
        "reason": "No validated local voice-activity detector is configured; FFmpeg loudness is not treated as speech evidence",
    }


def smooth_points(points, max_step, dead_zone=8, scene_cuts=None):
    if not points:
        return []
    result = [points[0]]
    scene_cuts = set(scene_cuts or ())
    for point in points[1:]:
        prior = result[-1]
        dx, dy = point.x - prior.x, point.y - prior.y
        if abs(dx) <= dead_zone: dx = 0
        if abs(dy) <= dead_zone: dy = 0
        length = max(abs(dx), abs(dy), 1)
        scale = 1.0 if point.time in scene_cuts else min(1.0, max_step / length)
        result.append(CropPoint(point.time, int(round(prior.x + dx * scale)), int(round(prior.y + dy * scale)), point.confidence))
    return result


def _metadata_dimensions(path):
    video = next((s for s in probe_media(path).get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise ClipError("Smart Reframe requires a video stream")
    return int(video["width"]), int(video["height"])


def _opencv_detector():
    try:
        import cv2  # optional dependency; never installed here
        if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "data"):
            return None
        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        cascade = cv2.CascadeClassifier(cascade_path)
        if cascade.empty():
            return None
        return cv2, cascade
    except (ImportError, AttributeError, OSError):
        return None


def analyze_reframe(input_path, start, duration, sample_fps=DEFAULT_SAMPLE_FPS, max_samples=MAX_SAMPLES):
    """Build a deterministic crop plan. Uses OpenCV only when already present."""
    if start < 0 or sample_fps <= 0 or max_samples < 1 or duration <= 0:
        raise ClipError("Invalid Smart Reframe analysis limits")
    width, height = _metadata_dimensions(input_path)
    crop_w, crop_h = crop_geometry(width, height)
    center_x, center_y = clamp_crop((width - crop_w) // 2, (height - crop_h) // 2, crop_w, crop_h, width, height)
    count = min(max_samples, max(1, int(math.ceil(duration * sample_fps))))
    times = [round(duration * index / max(1, count - 1), 3) for index in range(count)]
    detector = _opencv_detector()
    if detector is None:
        points = [CropPoint(time, center_x, center_y, 0.0) for time in times]
        return _plan(width, height, crop_w, crop_h, points, "center_fallback", "OpenCV face detector is unavailable")

    cv2, cascade = detector
    capture = cv2.VideoCapture(str(input_path))
    if not capture.isOpened():
        points = [CropPoint(time, center_x, center_y, 0.0) for time in times]
        return _plan(width, height, crop_w, crop_h, points, "center_fallback", "Could not decode source frames")
    previous_gray = None
    scene_cuts = []
    points = []
    detected_samples = 0
    detected_faces = 0
    misses = 0
    tracks = []
    next_track_id = 1
    selected_track_id = None
    subject_switches = 0
    try:
        for time in times:
            capture.set(cv2.CAP_PROP_POS_MSEC, (start + time) * 1000)
            ok, frame = capture.read()
            if not ok:
                misses += 1
                prior = points[-1] if points and misses <= MAX_HOLD_SAMPLES else CropPoint(time, center_x, center_y, 0.0)
                points.append(CropPoint(time, prior.x, prior.y, 0.0)); continue
            scale = min(1.0, MAX_ANALYSIS_EDGE / max(frame.shape[0], frame.shape[1]))
            analysis = cv2.resize(frame, None, fx=scale, fy=scale) if scale < 1 else frame
            gray = cv2.cvtColor(analysis, cv2.COLOR_BGR2GRAY)
            scene_cut = False
            if previous_gray is not None and gray.shape == previous_gray.shape:
                if float(cv2.absdiff(gray, previous_gray).mean()) >= 35.0:
                    scene_cuts.append(time)
                    scene_cut = True
            previous_gray = gray
            faces = valid_detections(cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(28, 28)), analysis.shape[1], analysis.shape[0])
            detected_faces += len(faces)
            if scene_cut:
                tracks = []
                selected_track_id = None
            tracks, next_track_id = associate_face_tracks(
                tracks, faces, analysis.shape[1], analysis.shape[0], next_track_id
            )
            chosen_track = select_primary_track(tracks, selected_track_id)
            if chosen_track:
                detected_samples += 1
                misses = 0
                if selected_track_id is not None and chosen_track["id"] != selected_track_id:
                    subject_switches += 1
                selected_track_id = chosen_track["id"]
                x, y, w, h = chosen_track["box"]
                cx = int((x + w / 2) / scale); cy = int((y + h / 2) / scale)
                px, py = clamp_crop(cx - crop_w // 2, cy - crop_h // 2, crop_w, crop_h, width, height)
                points.append(CropPoint(time, px, py, 1.0))
            else:
                misses += 1
                prior = points[-1] if points and misses <= MAX_HOLD_SAMPLES else CropPoint(time, center_x, center_y, 0.0)
                points.append(CropPoint(time, prior.x, prior.y, 0.0))
    finally:
        capture.release()
    detected = any(point.confidence > 0 for point in points)
    max_step = max(16, crop_w // 12)
    points = smooth_points(points, max_step=max_step, scene_cuts=scene_cuts)
    return _plan(
        width, height, crop_w, crop_h, points,
        "subject_reframe" if detected else "center_fallback",
        None if detected else "No reliable visual face detected",
        face_samples=detected_samples,
        face_detections=detected_faces,
        scene_cuts=len(scene_cuts),
        face_track_count=next_track_id - 1,
        selected_track_id=selected_track_id,
        subject_switches=subject_switches,
        speech_evidence=speech_activity_evidence(input_path),
    )


def _plan(
    width, height, crop_w, crop_h, points, mode, reason, face_samples=0,
    face_detections=0, scene_cuts=0, face_track_count=0, selected_track_id=None,
    subject_switches=0, speech_evidence=None,
):
    fallback = mode == "center_fallback"
    speaker_reason = (speech_evidence or {}).get(
        "reason", "Visual face tracking does not establish who is speaking"
    )
    return {
        "mode": mode,
        "fallback": fallback,
        "center_fallback": fallback,
        "tracking_applied": mode == "subject_reframe",
        "face_detected": face_samples > 0,
        "face_samples": int(face_samples),
        "face_detections": int(face_detections),
        "face_track_count": int(face_track_count),
        "selected_track_id": selected_track_id,
        "subject_switches": int(subject_switches),
        "scene_cuts": int(scene_cuts),
        "reason": reason,
        "active_speaker_evidence": {
            "available": False,
            "reason": speaker_reason,
        },
        "source_width": width,
        "source_height": height,
        "crop_width": crop_w,
        "crop_height": crop_h,
        "points": [{"time": p.time, "x": p.x, "y": p.y, "confidence": p.confidence} for p in points],
    }


def validate_plan(plan):
    """Reject malformed trajectory metadata before it becomes an FFmpeg filter."""
    if not isinstance(plan, dict):
        raise ClipError("Smart Reframe plan must be an object")
    width, height = int(plan["source_width"]), int(plan["source_height"])
    crop_w, crop_h = int(plan["crop_width"]), int(plan["crop_height"])
    points = plan["points"]
    if plan.get("mode") not in {"subject_reframe", "center_fallback"} or not isinstance(points, list) or not points:
        raise ClipError("Smart Reframe plan is incomplete")
    prior_time = -1.0
    checked = []
    for point in points:
        time = float(point["time"])
        x, y = int(point["x"]), int(point["y"])
        if not math.isfinite(time) or time < prior_time:
            raise ClipError("Smart Reframe points must have ordered non-negative times")
        if (x, y) != clamp_crop(x, y, crop_w, crop_h, width, height):
            raise ClipError("Smart Reframe point is outside the source frame")
        checked.append({"time": time, "x": x, "y": y, "confidence": float(point.get("confidence", 0.0))})
        prior_time = time
    return checked


def crop_expression(points, axis):
    """Build an FFmpeg crop x/y time expression using linear interpolation."""
    if axis not in {"x", "y"} or not points:
        raise ClipError("Smart Reframe plan has no crop points")
    key = axis
    expression = str(int(points[-1][key]))
    for left, right in reversed(list(zip(points, points[1:]))):
        start, end = float(left["time"]), float(right["time"])
        if end <= start:
            continue
        value = f"{int(left[key])}+({int(right[key])}-{int(left[key])})*(t-{start:.3f})/{end - start:.3f}"
        expression = f"if(lt(t,{end:.3f}),{value},{expression})"
    return expression
