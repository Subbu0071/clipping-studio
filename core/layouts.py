"""CPU bounded multi-person portrait layout planning.

Layout plans are additive manifest data. They use visual face positions only;
active-speaker evidence is neither required nor consumed.
"""
from __future__ import annotations

import math
from pathlib import Path

from core.clip_video import ClipError, probe_media
from core.smart_reframe import (_metadata_dimensions, _opencv_detector,
                                associate_face_tracks, crop_geometry,
                                select_primary_track, valid_detections)

LAYOUTS = {"solo_focus", "dual_stacked", "side_by_side", "caption_safe"}
DEFAULT_LAYOUT = "solo_focus"
MAX_LAYOUT_SAMPLES = 30


def validate_layout_mode(value):
    mode = str(value or DEFAULT_LAYOUT).strip().lower()
    if mode not in LAYOUTS:
        raise ClipError(f"Unsupported layout mode: {mode}")
    return mode


def _panel_crop(width, height, ratio, center_x, center_y):
    if width <= 0 or height <= 0 or ratio <= 0:
        raise ClipError("Invalid layout geometry")
    if width / height > ratio:
        crop_h, crop_w = height, int(height * ratio)
    else:
        crop_w, crop_h = width, int(width / ratio)
    crop_w -= crop_w % 2
    crop_h -= crop_h % 2
    if crop_w < 2 or crop_h < 2:
        raise ClipError("Layout crop is too small")
    x = max(0, min(width - crop_w, int(center_x - crop_w / 2)))
    y = max(0, min(height - crop_h, int(center_y - crop_h / 2)))
    return {"x": x, "y": y, "width": crop_w, "height": crop_h}


def _face_center(track):
    x, y, w, h = track["box"]
    return x + w / 2, y + h / 2


def analyze_layout(input_path, start, duration, layout_mode=DEFAULT_LAYOUT,
                   sample_fps=1.0, max_samples=MAX_LAYOUT_SAMPLES):
    """Plan solo or two-person panels from bounded OpenCV face observations."""
    mode = validate_layout_mode(layout_mode)
    if start < 0 or duration <= 0 or sample_fps <= 0 or max_samples < 1:
        raise ClipError("Invalid layout analysis limits")
    width, height = _metadata_dimensions(input_path)
    count = min(max_samples, max(1, math.ceil(duration * sample_fps)))
    times = [round(duration * i / max(1, count - 1), 3) for i in range(count)]
    detector = _opencv_detector()
    tracks, next_id = [], 1
    selected = []
    if detector:
        cv2, cascade = detector
        capture = cv2.VideoCapture(str(input_path))
        try:
            for time in times:
                capture.set(cv2.CAP_PROP_POS_MSEC, (start + time) * 1000)
                ok, frame = capture.read()
                if not ok:
                    continue
                scale = min(1.0, 480 / max(frame.shape[0], frame.shape[1]))
                image = cv2.resize(frame, None, fx=scale, fy=scale) if scale < 1 else frame
                faces = valid_detections(cascade.detectMultiScale(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), scaleFactor=1.15, minNeighbors=5, minSize=(28, 28)), image.shape[1], image.shape[0])
                tracks, next_id = associate_face_tracks(tracks, faces, image.shape[1], image.shape[0], next_id)
                visible = sorted((track for track in tracks if track.get("misses", 0) == 0), key=lambda item: (-item.get("hits", 0), -item["box"][2] * item["box"][3], item["id"]))
                chosen = visible[:2] if len(visible) >= 2 else visible
                selected.append((time, [((x := _face_center(track))[0] / scale, x[1] / scale) for track in chosen]))
        finally:
            capture.release()
    two_faces = mode in {"dual_stacked", "side_by_side"} and any(len(faces) >= 2 for _, faces in selected)
    if mode in {"dual_stacked", "side_by_side"} and not two_faces:
        return {"mode": "solo_focus", "requested_mode": mode, "fallback": True,
                "reason": "Two reliable visible face tracks were not available", "points": []}
    if mode == "solo_focus":
        return {"mode": mode, "requested_mode": mode, "fallback": False, "reason": None, "points": []}
    ratio = 1080 / 960 if mode == "dual_stacked" else 540 / 1920
    points = []
    for time, faces in selected:
        if len(faces) >= 2:
            points.append({"time": time, "a": _panel_crop(width, height, ratio, *faces[0]), "b": _panel_crop(width, height, ratio, *faces[1])})
    return {"mode": mode, "requested_mode": mode, "fallback": False, "reason": None,
            "source_width": width, "source_height": height, "points": points,
            "caption_safe_margin": 0.12 if mode == "caption_safe" else 0.0}


def validate_layout_plan(plan):
    if not isinstance(plan, dict):
        raise ClipError("Layout plan must be an object")
    mode = validate_layout_mode(plan.get("mode"))
    if plan.get("fallback"):
        return {"mode": "solo_focus", "fallback": True, "reason": plan.get("reason")}
    if mode in {"solo_focus", "caption_safe"}:
        return {"mode": mode, "fallback": False, "reason": plan.get("reason")}
    width, height = int(plan["source_width"]), int(plan["source_height"])
    ratio = 1080 / 960 if mode == "dual_stacked" else 540 / 1920
    checked = []
    previous = -1.0
    for point in plan.get("points", []):
        time = float(point["time"])
        if not math.isfinite(time) or time < previous:
            raise ClipError("Layout points must be ordered")
        row = {"time": time}
        for key in ("a", "b"):
            panel = point[key]
            expected = _panel_crop(width, height, ratio, panel["x"] + panel["width"] / 2, panel["y"] + panel["height"] / 2)
            if {k: int(panel[k]) for k in ("x", "y", "width", "height")} != expected:
                raise ClipError("Layout crop is outside source bounds")
            row[key] = expected
        checked.append(row)
        previous = time
    if not checked:
        raise ClipError("Layout plan has no two-person points")
    return {"mode": mode, "fallback": False, "reason": plan.get("reason"), "source_width": width, "source_height": height, "points": checked}
