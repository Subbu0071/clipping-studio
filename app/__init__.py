"""Local Flask dashboard for the clipping studio."""

import json
import hashlib
import hmac
import math
import shutil
import subprocess
import threading
import uuid
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from core.clip_video import ClipError, media_duration, probe_media
from core.detect_highlights import detect_for_mode
from services.import_video import import_local, download_url, validate_video
from core.batch_clips import run_batch
from services.subtitles import write_srt, write_ass, write_vtt, burn_subtitles, transcript_captions, validate_style, parse_caption_text
from storage.job_storage import JobStore, SCHEMA_VERSION
from storage.trash_storage import TrashStorage
from storage.editing_state import SCHEMA_VERSION as EDITING_STATE_SCHEMA, initialize as initialize_editing_state, update_clip as update_editing_clip
from core.smart_reframe import analyze_reframe
from core.project_naming import clip_filename, clip_title, project_name, slugify
from core.transcription import readiness as transcription_readiness
from core.layouts import analyze_layout, validate_layout_mode
from storage.asset_resolver import AssetResolutionError, build_inventory, resolve_asset
from storage.editing_state import validate_segments, project_segments_to_trim, validate_audio_state
from core.transcription import TranscriptionUnavailable, transcribe as transcribe_asset
from core.layout_settings import validate_layout_settings
from services.layout_render import render_layout
from core.visual_settings import validate_visual_settings
from services.visual_render import render_visual
from services.export_render import render_combined
from services.audio_render import render_audio, render_multitrack, validate_audio_settings
from services.storytelling_layout import validate_storytelling_settings


ROOT = Path(__file__).resolve().parents[1]
APP_VERSION = "phase8.2"
HEALTH_CONTRACT = "phase8.2-project-trash-1"
APP_INSTANCE_ID = hashlib.sha256(str(ROOT.resolve()).lower().encode("utf-8")).hexdigest()[:16]
VIDEO_EXTENSIONS = {".avi", ".m4v", ".mkv", ".mov", ".mp4", ".webm"}

def frontend_build_fingerprint():
    digest = hashlib.sha256()
    for relative in ("web/templates/index.html", "web/static/js/app.js", "web/static/css/styles.css", "web/static/css/reframe.css", "web/static/css/studios.css", "web/static/css/subtitle-studio.css", "web/static/css/subtitle-editing.css"):
        path = ROOT / relative
        digest.update(relative.encode("utf-8")); digest.update(path.read_bytes() if path.is_file() else b"missing")
    return digest.hexdigest()[:16]

FRONTEND_BUILD = frontend_build_fingerprint()

def backend_build_fingerprint():
    digest = hashlib.sha256()
    for relative in ("app/__init__.py",):
        path = Path(__file__).resolve().parents[1] / relative
        digest.update(relative.encode("utf-8")); digest.update(path.read_bytes() if path.is_file() else b"missing")
    return digest.hexdigest()[:16]

BACKEND_BUILD = backend_build_fingerprint()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_child(root, relative):
    root = root.resolve()
    candidate = (root / relative).resolve()
    if candidate != root and root not in candidate.parents:
        raise ClipError("Unsafe media path")
    return candidate


def metadata_summary(path):
    metadata = validate_video(path)
    video = next(stream for stream in metadata["streams"] if stream.get("codec_type") == "video")
    return {
        "filename": path.name,
        "duration": round(media_duration(metadata), 3),
        "width": video.get("width"),
        "height": video.get("height"),
        "has_audio": any(stream.get("codec_type") == "audio" for stream in metadata["streams"]),
    }


def project_media_root(app, job):
    configured = job.get("project_output_dir") if isinstance(job, dict) else None
    if configured:
        candidate = Path(configured).resolve()
        root = Path(app.config["PROJECTS_DIR"]).resolve()
        if candidate == root or root in candidate.parents:
            return candidate
    return (Path(app.config["JOB_DIR"]) / str(job.get("id", ""))).resolve()


def atomic_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".project-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n"); handle.flush(); os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def video_identifier(secret, path):
    return hmac.new(secret.encode("utf-8"), str(path.resolve()).encode("utf-8"), hashlib.sha256).hexdigest()[:24]


class JobManager:
    def __init__(self, app):
        self.app = app
        self.jobs = {}
        self.queue = []
        self.condition = threading.Condition()
        self.store = JobStore(app.config["METADATA_DIR"])
        self._load_saved_jobs()
        self.thread = threading.Thread(target=self._worker, daemon=True, name="clip-studio-worker")
        self.thread.start()

    def _load_saved_jobs(self):
        for job in self.store.load_all():
            if job.get("status") in {"queued", "running"}:
                job["status"] = "interrupted"
                job["stage"] = "Interrupted by application restart"
                job["error"] = "The application stopped before this job completed; it was not rerun automatically."
                job["updated_at"] = utc_now()
                self.store.save(job)
            self.jobs[job["id"]] = job
        self._recover_legacy_jobs()

    def _recover_legacy_jobs(self):
        root = self.app.config["JOB_DIR"].resolve()
        for job_dir in root.iterdir():
            if not job_dir.is_dir() or job_dir.name in self.jobs or not re.fullmatch(r"[0-9a-f]{32}", job_dir.name):
                continue
            manifest = job_dir / "manifest.json"
            clips_dir = job_dir / "clips"
            if not manifest.is_file() or not clips_dir.is_dir():
                continue
            try:
                entries = json.loads(manifest.read_text(encoding="utf-8"))
                if not isinstance(entries, list) or not entries:
                    continue
                clips = []
                for index, entry in enumerate(entries):
                    filename = entry.get("filename")
                    clip_path = safe_child(clips_dir, filename)
                    if not clip_path.is_file() or clip_path.suffix.lower() != ".mp4":
                        raise ClipError("Recovered clip is missing")
                    clip = {**entry, **metadata_summary(clip_path), "media_url": f"/media/{job_dir.name}/clips/{filename}", "thumbnail_url": f"/media/{job_dir.name}/thumbs/{index:02d}.jpg", "caption_available": False, "caption_status": "Caption status unavailable for legacy job"}
                    vtt = job_dir / "captions" / f"{Path(filename).stem}.vtt"
                    if vtt.is_file():
                        clip.update({"caption_available": True, "caption_status": "Captions ready", "caption_url": f"/media/{job_dir.name}/captions/{vtt.name}"})
                    clips.append(clip)
                job = {"id": job_dir.name, "status": "complete", "stage": "Recovered from disk", "progress": 100, "source": {"kind": "recovered"}, "created_at": utc_now(), "updated_at": utc_now(), "clips": clips, "error": None, "detection": {"mode": "unknown", "fallback": False, "recovered": True}}
                self.jobs[job["id"]] = job
                self.store.save(job)
            except (OSError, ValueError, TypeError, ClipError, json.JSONDecodeError):
                continue

    def submit(self, source):
        job_id = uuid.uuid4().hex
        display_name, project_slug = project_name(source.get("project_name"), source.get("source_title"), source.get("filename"), job_id)
        source = {**source, "project_name": source.get("project_name") or "", "project_display_name": display_name, "project_slug": project_slug}
        job = {
            "id": job_id,
            "status": "queued",
            "stage": "Waiting for the worker",
            "progress": 0,
            "source": source,
            "created_at": utc_now(),
            "clips": [],
            "project_display_name": display_name,
            "project_slug": project_slug,
            "project_id": job_id,
            "error": None,
            "updated_at": utc_now(),
        }
        with self.condition:
            self.jobs[job_id] = job
            self.store.save(job)
            self.queue.append(job_id)
            self.condition.notify()
        return job

    def _update(self, job_id, **changes):
        with self.condition:
            self.jobs[job_id].update(changes)
            self.jobs[job_id]["updated_at"] = utc_now()
            try:
                self.store.save(self.jobs[job_id])
            except ClipError:
                # Unit fixtures may use short synthetic IDs; real submissions are UUIDs.
                pass

    def _worker(self):
        while True:
            with self.condition:
                while not self.queue:
                    self.condition.wait()
                job_id = self.queue.pop(0)
            try:
                self._run(job_id)
            except Exception as exc:
                self._update(job_id, status="failed", stage="Processing stopped", error=str(exc), progress=0)

    def _run(self, job_id):
        job = self.jobs[job_id]
        source = job["source"]
        job_dir = self.app.config["JOB_DIR"] / job_id
        clips_dir = job_dir / "clips"
        manifest_path = job_dir / "manifest.json"
        staging_dir = self.app.config["STAGING_DIR"] / job_id
        job_dir.mkdir(parents=True, exist_ok=False)
        staging_dir.mkdir(parents=True, exist_ok=False)
        try:
            self._update(job_id, status="running", stage="Importing source", progress=10)
            if source["kind"] == "file":
                imported = import_local(Path(source["path"]), self.app.config["INPUT_DIR"], reuse_existing=True)
            elif source["kind"] == "existing":
                imported = resolve_managed_video(self.app, source["video_id"])
            elif source["kind"] == "retry_existing":
                imported = Path(source["path"]).resolve()
                if self.app.config["INPUT_DIR"].resolve() not in imported.parents or not imported.is_file():
                    raise ClipError("The managed source for this retry is no longer available")
                validate_video(imported)
            else:
                imported = download_url(source["url"], self.app.config["INPUT_DIR"])
            source_metadata = metadata_summary(imported)
            self._update(job_id, stage="Source ready", progress=25, input_path=str(imported), source={**source, **source_metadata})

            self._update(job_id, stage="Finding highlight candidates", progress=35)
            manifest, detection = detect_for_mode(
                imported,
                source["max_clips"],
                source["min_duration"],
                source["max_duration"],
                source.get("mode", "basic"),
                job_dir / "transcription",
            )
            if detection.get("transcript"):
                (job_dir / "transcript.json").write_text(json.dumps(detection["transcript"], indent=2) + "\n", encoding="utf-8")
            framing_mode = source.get("framing_mode", "auto_smart")
            layout_mode = source.get("layout_mode", "solo_focus")
            for entry in manifest:
                entry["framing_mode"] = framing_mode
                if framing_mode == "storytelling":
                    entry["storytelling"] = source.get("storytelling") or {}
            if framing_mode in {"smart", "auto_smart"}:
                self._update(job_id, stage="Planning visual reframing", progress=48)
                for entry in manifest:
                    entry["framing"] = analyze_reframe(imported, entry["start"], entry["duration"])
            if layout_mode != "solo_focus":
                self._update(job_id, stage="Planning composition layout", progress=50)
                for entry in manifest:
                    entry["layout"] = analyze_layout(imported, entry["start"], entry["duration"], layout_mode)
            used_names = set()
            for index, entry in enumerate(manifest):
                title = clip_title(entry, detection.get("transcript"), source.get("project_display_name") or source.get("filename"), index)
                entry["title"] = title
                entry["filename"] = clip_filename(title, index, used_names)
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            self._update(job_id, stage=f"Exporting {len(manifest)} clips", progress=55, detection={key: value for key, value in detection.items() if key != "transcript"})
            results = run_batch(imported, manifest_path, clips_dir)
            failures = [message for _, success, message in results if not success]
            if failures:
                raise ClipError("; ".join(failures))
            clips = []
            transcript = detection.get("transcript")
            caption_dir = job_dir / "captions"
            caption_enabled = bool(source.get("captions_enabled"))
            for index, entry in enumerate(manifest):
                clip_path = safe_child(clips_dir, entry["filename"])
                clip_metadata = metadata_summary(clip_path)
                self._thumbnail(clip_path, job_dir / "thumbs" / f"{index:02d}.jpg")
                clip_info = {
                    **entry,
                    **clip_metadata,
                    "media_url": f"/media/{job_id}/clips/{entry['filename']}",
                    "thumbnail_url": f"/media/{job_id}/thumbs/{index:02d}.jpg",
                    "caption_available": False,
                    "caption_status": "Captions unavailable",
                    "framing_mode": entry.get("framing_mode") or (entry.get("framing") or {}).get("mode", "full_content"),
                    "framing_fallback": bool((entry.get("framing") or {}).get("fallback", False)),
                    "framing_reason": (entry.get("framing") or {}).get("reason"),
                    "face_detected": bool((entry.get("framing") or {}).get("face_detected", False)),
                    "tracking_applied": bool((entry.get("framing") or {}).get("tracking_applied", False)),
                    "center_fallback": bool((entry.get("framing") or {}).get("center_fallback", False)),
                    "face_samples": int((entry.get("framing") or {}).get("face_samples", 0)),
                    "face_detections": int((entry.get("framing") or {}).get("face_detections", 0)),
                    "face_track_count": int((entry.get("framing") or {}).get("face_track_count", 0)),
                    "subject_switches": int((entry.get("framing") or {}).get("subject_switches", 0)),
                    "active_speaker_evidence": (entry.get("framing") or {}).get("active_speaker_evidence"),
                    "layout_mode": (entry.get("layout") or {}).get("mode", "solo_focus"),
                    "layout_requested": (entry.get("layout") or {}).get("requested_mode", "solo_focus"),
                    "layout_fallback": bool((entry.get("layout") or {}).get("fallback", False)),
                    "layout_reason": (entry.get("layout") or {}).get("reason"),
                    "trash_item_id": self.app.trash_storage._item_id(job_id, entry["filename"]),
                }
                if transcript:
                    caption_dir.mkdir(exist_ok=True)
                    captions = transcript_captions(transcript, entry["start"], entry["start"] + entry["duration"])
                    vtt = caption_dir / f"{Path(entry['filename']).stem}.vtt"
                    ass = caption_dir / f"{Path(entry['filename']).stem}.ass"
                    write_vtt(captions, vtt); write_ass(captions, ass)
                    clip_info.update({"caption_available": bool(captions), "caption_status": "Captions ready" if captions else "No transcript text in this clip", "caption_url": f"/media/{job_id}/captions/{vtt.name}"})
                    if caption_enabled and captions:
                        burned = caption_dir / f"{Path(entry['filename']).stem}-captioned.mp4"
                        burn_subtitles(clip_path, ass, burned)
                        clip_info["captioned_media_url"] = f"/media/{job_id}/captions/{burned.name}"
                        clip_info["display_media_url"] = clip_info["captioned_media_url"]
                clips.append(clip_info)
            self._update(job_id, caption_preference=caption_enabled)
            self._update(job_id, status="complete", stage="Ready to review", progress=100, clips=clips)
            self._organize_project(job_id)
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
            if source["kind"] == "file":
                Path(source["path"]).unlink(missing_ok=True)

    def _organize_project(self, job_id):
        job = self.jobs[job_id]
        job_dir = self.app.config["JOB_DIR"] / job_id
        project_dir = self.app.config["PROJECTS_DIR"] / f"{job.get('project_slug', 'untitled-project')}_{job_id[:8]}"
        if project_dir.exists():
            project_dir = self.app.config["PROJECTS_DIR"] / f"{job.get('project_slug', 'untitled-project')}_{job_id}"
        project_dir.mkdir(parents=True, exist_ok=False)
        for old_name, new_name in (("clips", "shorts"), ("captions", "captions"), ("thumbs", "thumbnails")):
            source = job_dir / old_name
            if source.is_dir():
                shutil.move(str(source), str(project_dir / new_name))
        clips = []
        for index, clip in enumerate(job.get("clips", [])):
            item = dict(clip)
            filename = item.get("filename")
            if filename:
                item["media_url"] = f"/media/{job_id}/project/shorts/{filename}"
                item["thumbnail_url"] = f"/media/{job_id}/project/thumbnails/{index:02d}.jpg"
                for key in ("caption_url", "captioned_media_url"):
                    if item.get(key):
                        item[key] = f"/media/{job_id}/project/captions/{Path(item[key]).name}"
            clips.append(item)
        job["clips"] = clips
        job["project_output_dir"] = str(project_dir.resolve())
        job["project_output_relative"] = str(project_dir.resolve().relative_to(self.app.config["PROJECTS_DIR"].resolve()))
        manifest = {"schema_version": "project.v1", "project_id": job_id, "job_id": job_id, "project_display_name": job.get("project_display_name"), "project_slug": job.get("project_slug"), "creation_timestamp": job.get("created_at"), "source_reference": {"kind": (job.get("source") or {}).get("kind")}, "source_display_name": (job.get("source") or {}).get("filename"), "project_status": job.get("status"), "generation_settings": {key: (job.get("source") or {}).get(key) for key in ("max_clips", "min_duration", "max_duration", "mode", "framing_mode", "storytelling")}, "layout_mode": (job.get("source") or {}).get("layout_mode"), "caption_preferences": {"enabled": bool((job.get("source") or {}).get("captions_enabled"))}, "clips": [{"clip_id": hashlib.sha256(f"clip:{job_id}:{clip.get('filename')}".encode()).hexdigest()[:32], "display_name": clip.get("title") or Path(clip.get("filename", "Short")).stem, "filename": clip.get("filename"), "start": clip.get("start"), "end": round(float(clip.get("start", 0)) + float(clip.get("duration", 0)), 3), "duration": clip.get("duration"), "media_path": f"shorts/{clip.get('filename')}", "framing_mode": clip.get("framing_mode"), "storytelling": clip.get("storytelling")} for clip in clips], "assets": {"owned": True, "shared_source": False}}
        atomic_json(project_dir / "metadata" / "project.json", manifest)
        self._update(job_id, clips=clips, project_output_dir=str(project_dir.resolve()), project_output_relative=job["project_output_relative"], project_manifest_relative=f"{job['project_output_relative']}/metadata/project.json")

    @staticmethod
    def _thumbnail(video_path, thumbnail_path):
        thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", "0.5", "-i", str(video_path),
             "-frames:v", "1", "-vf", "scale=270:-2", str(thumbnail_path)],
            capture_output=True, text=True, check=False,
        )
        if result.returncode != 0:
            raise ClipError(f"Thumbnail generation failed: {result.stderr.strip()}")

    def snapshot(self, job_id):
        with self.condition:
            if job_id not in self.jobs:
                return None
            return dict(self.jobs[job_id])

    def all_jobs(self):
        with self.condition:
            return [dict(job) for job in self.jobs.values()]


def create_app(test_config=None):
    app = Flask(
        __name__,
        template_folder=str(ROOT / "web" / "templates"),
        static_folder=str(ROOT / "web" / "static"),
        static_url_path="/static",
    )
    app.config.from_mapping(
        MAX_CONTENT_LENGTH=500 * 1024 * 1024,
        MIN_FREE_BYTES=100 * 1024 * 1024,
        INPUT_DIR=ROOT / "input",
        JOB_DIR=ROOT / "output" / "web_jobs",
        METADATA_DIR=ROOT / "output" / "projects",
        PROJECTS_DIR=ROOT / "output" / "projects",
        STAGING_DIR=ROOT / ".web_staging",
        SECRET_KEY=uuid.uuid4().hex,
    )
    if test_config:
        app.config.update(test_config)
        if "METADATA_DIR" not in test_config:
            app.config["METADATA_DIR"] = Path(app.config["JOB_DIR"]) / "_projects"
        if "PROJECTS_DIR" not in test_config:
            app.config["PROJECTS_DIR"] = app.config["METADATA_DIR"]
    app.config["INPUT_DIR"] = Path(app.config["INPUT_DIR"])
    app.config["JOB_DIR"] = Path(app.config["JOB_DIR"])
    app.config["METADATA_DIR"] = Path(app.config["METADATA_DIR"])
    app.config["PROJECTS_DIR"] = Path(app.config.get("PROJECTS_DIR", app.config["METADATA_DIR"]))
    app.config["STAGING_DIR"] = Path(app.config["STAGING_DIR"])
    app.config["INPUT_DIR"].mkdir(parents=True, exist_ok=True)
    app.config["JOB_DIR"].mkdir(parents=True, exist_ok=True)
    app.config["METADATA_DIR"].mkdir(parents=True, exist_ok=True)
    app.config["PROJECTS_DIR"].mkdir(parents=True, exist_ok=True)
    app.config["STAGING_DIR"].mkdir(parents=True, exist_ok=True)
    app.job_manager = JobManager(app)
    app.trash_storage = TrashStorage(app)
    app.subtitle_jobs = {}
    app.subtitle_jobs_lock = threading.RLock()

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_error):
        return jsonify({"error": "Upload exceeds the configured 500 MB limit"}), 413

    @app.get("/static/app.js")
    def legacy_app_js():
        return send_from_directory(Path(app.static_folder) / "js", "app.js")

    @app.get("/static/styles.css")
    def legacy_styles():
        return send_from_directory(Path(app.static_folder) / "css", "styles.css")

    @app.get("/static/reframe.css")
    def legacy_reframe_styles():
        return send_from_directory(Path(app.static_folder) / "css", "reframe.css")

    @app.get("/")
    def index():
        response = render_template("index.html", app_version=APP_VERSION, frontend_build=FRONTEND_BUILD)
        return response, 200, {"Cache-Control": "no-store, max-age=0"}

    @app.get("/api/health")
    def health():
        usage = shutil.disk_usage(app.config["INPUT_DIR"])
        port = request.environ.get("SERVER_PORT") or request.host.rsplit(":", 1)[-1]
        return jsonify({"ok": True, "version": APP_VERSION, "frontend_build": FRONTEND_BUILD, "backend_build": BACKEND_BUILD, "repository_id": APP_INSTANCE_ID, "health_contract": HEALTH_CONTRACT, "instance_id": APP_INSTANCE_ID, "port": str(port), "free_bytes": usage.free, "upload_limit_bytes": app.config["MAX_CONTENT_LENGTH"]})

    @app.get("/api/settings")
    def settings():
        status = transcription_readiness()
        return jsonify({"version": APP_VERSION, "frontend_build": FRONTEND_BUILD, "ffmpeg": status["ffmpeg"], "ffprobe": status["ffprobe"], "whisper_cpp": status["runtime_validated"], "transcription": status, "port": os.environ.get("CLIPPING_STUDIO_PORT", request.host.rsplit(":", 1)[-1])})

    @app.get("/api/transcription/readiness")
    def transcription_status():
        return jsonify(transcription_readiness())

    def studio_assets():
        records = [app.job_manager.snapshot(job_id) for job_id in app.job_manager.jobs]
        trashed = {str(job.get("id")) for job in records if job and (job.get("project_trashed") or job.get("project_deleted") or app.trash_storage.project_is_trashed(job.get("id")))}
        return build_inventory(records, job_root=app.config["JOB_DIR"], projects_root=app.config["PROJECTS_DIR"], trashed_project_ids=trashed)

    @app.get("/api/studios/media")
    def studio_media():
        try:
            assets = studio_assets()
            projects = {}
            for asset in assets:
                project = projects.setdefault(asset.project_id, {"project_id": asset.project_id, "display_name": next((j.get("project_display_name") or (j.get("source") or {}).get("filename") or asset.project_id for j in app.job_manager.jobs.values() if str(j.get("id")) == asset.project_id), asset.project_id), "assets": []})
                project["assets"].append(asset.to_dict())
            return jsonify({"projects": list(projects.values()), "asset_count": len(assets)})
        except AssetResolutionError as exc:
            return jsonify({"error": str(exc)}), 409

    @app.get("/api/studios/projects/<project_id>/audio-library")
    def audio_library(project_id):
        snapshot = app.job_manager.snapshot(project_id)
        if snapshot is None: return jsonify({"error": "Project not found"}), 404
        return jsonify({"audio": snapshot.get("audio_assets") or []})

    @app.post("/api/studios/projects/<project_id>/audio-library/import")
    def import_audio_asset(project_id):
        snapshot = app.job_manager.snapshot(project_id)
        if snapshot is None: return jsonify({"error": "Project not found"}), 404
        upload = request.files.get("file")
        if upload is None or not upload.filename: return jsonify({"error": "Choose an audio file"}), 400
        allowed = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}; suffix = Path(upload.filename).suffix.lower()
        if suffix not in allowed: return jsonify({"error": "Unsupported audio format"}), 400
        audio_root = safe_child(project_media_root(app, snapshot), "audio"); audio_root.mkdir(parents=True, exist_ok=True)
        asset_id = uuid.uuid4().hex; filename = f"{asset_id}{suffix}"; target = audio_root / filename; upload.save(target)
        try:
            probe = probe_media(target); streams = probe.get("streams") or []; audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
            if not audio: raise ClipError("File contains no audio stream")
            duration = float((probe.get("format") or {}).get("duration") or 0)
            if duration <= 0: raise ClipError("Audio duration is invalid")
            record = {"audio_asset_id": asset_id, "filename": upload.filename, "stored_filename": filename, "display_name": Path(upload.filename).stem, "duration": round(duration, 3), "codec": audio.get("codec_name"), "sample_rate": int(audio.get("sample_rate") or 0), "channels": int(audio.get("channels") or 0), "size": target.stat().st_size, "category": "other", "rights": {"status": "unverified"}, "media_url": f"/media/{project_id}/project/audio/{filename}"}
            assets = list(snapshot.get("audio_assets") or []); assets.append(record); app.job_manager._update(project_id, audio_assets=assets)
            return jsonify({"status": "imported", "audio": record}), 201
        except Exception as exc:
            target.unlink(missing_ok=True); return jsonify({"error": str(exc)}), 400

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>")
    def studio_asset_detail(project_id, asset_id):
        try:
            asset = resolve_asset(studio_assets(), asset_id=asset_id, project_id=project_id)
        except AssetResolutionError as exc:
            return jsonify({"error": str(exc)}), 404
        if asset.availability != "available": return jsonify({"error": asset.availability_reason or "Asset unavailable", "asset": asset.to_dict()}), 409
        state = app.job_manager.snapshot(project_id) or {}
        return jsonify({"asset": asset.to_dict(), "editing_state": {"project_id": project_id, "clip_id": asset.clip_id, "schema_version": EDITING_STATE_SCHEMA, "url": f"/api/projects/{project_id}/editing-state"}, "subtitle": {"caption_burn_in": asset.caption_burn_in, "caption_url": next((c.get("caption_url") for c in (state.get("clips") or []) + (state.get("edited_clips") or []) if c.get("clip_id") == asset.clip_id), None)}})

    def subtitle_asset(project_id, asset_id):
        try: return resolve_asset(studio_assets(), asset_id=asset_id, project_id=project_id)
        except AssetResolutionError as exc: raise ClipError(str(exc)) from exc

    def subtitle_state(project_id, asset):
        snapshot = app.job_manager.snapshot(project_id)
        if snapshot is None: raise ClipError("Project not found")
        clips = (snapshot.get("edited_clips") or []) + (snapshot.get("clips") or [])
        clip = next((item for item in clips if str(item.get("clip_id") or "") == asset.clip_id or str(item.get("filename")) == asset.filename), None)
        if clip is None: raise ClipError("Asset is not owned by this project")
        return snapshot, clip, initialize_editing_state({**snapshot, "editing_state": snapshot.get("editing_state") or {}}, clip)

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>/subtitles")
    def get_subtitles(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); snapshot, clip, state = subtitle_state(project_id, asset); entry = state["clip_states"][asset.clip_id]
            return jsonify({"asset": asset.to_dict(), "revision": entry.get("revision", 0), "captions": entry.get("captions", {"segments": [], "coordinate_space": "asset-relative"})})
        except ClipError as exc: return jsonify({"error": str(exc)}), 404

    @app.patch("/api/studios/projects/<project_id>/assets/<asset_id>/subtitles")
    def save_subtitles(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); payload = request.get_json(silent=True) or {}; expected = int(payload.get("revision", -1)); changes = {"captions": {"segments": payload.get("segments", []), "coordinate_space": payload.get("coordinate_space", "asset-relative")}}
            if payload.get("style") is not None:
                changes["captions"]["style"] = validate_style(payload.get("style"))
            with app.subtitle_jobs_lock:
                snapshot, clip, state = subtitle_state(project_id, asset); current = state["clip_states"][asset.clip_id].get("revision", 0)
                if expected != current: return jsonify({"error": "Subtitle revision conflict", "revision": current}), 409
                updated = update_editing_clip(state, asset.clip_id, changes, clip.get("duration", 0)); app.job_manager._update(project_id, editing_state=updated); entry = updated["clip_states"][asset.clip_id]
            return jsonify({"revision": entry["revision"], "captions": entry["captions"], "status": "saved"})
        except (ClipError, TypeError, ValueError) as exc: return jsonify({"error": str(exc)}), 400

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>/subtitles/export")
    def export_studio_subtitles(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id, asset_id); _,clip,state=subtitle_state(project_id, asset); entry=state["clip_states"][asset.clip_id]; captions=entry.get("captions",{}); items=validate_segments(captions.get("segments",[]), clip.get("duration",0), captions.get("coordinate_space","asset-relative")); fmt=(request.args.get("format") or "srt").lower()
            if fmt not in {"srt","vtt","ass"}: return jsonify({"error":"Format must be srt, vtt or ass"}),400
            temp=Path(tempfile.gettempdir()) / f"clipping-export-{uuid.uuid4().hex}.{fmt}"; (write_srt if fmt=="srt" else write_vtt if fmt=="vtt" else write_ass)(items,temp, captions.get("style",{})) if fmt=="ass" else (write_srt if fmt=="srt" else write_vtt)(items,temp)
            data=temp.read_bytes(); temp.unlink(missing_ok=True); mime={"srt":"application/x-subrip","vtt":"text/vtt","ass":"text/x-ass"}[fmt]
            return Response(data,mimetype=mime,headers={"Content-Disposition":f'attachment; filename="{Path(asset.filename).stem}.{fmt}"'})
        except (ClipError,ValueError,TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.post("/api/studios/projects/<project_id>/assets/<asset_id>/subtitles/import")
    def import_studio_subtitles(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); _, clip, state = subtitle_state(project_id, asset)
            upload = request.files.get("file")
            if upload is None: raise ClipError("Choose an SRT or WebVTT file")
            suffix = Path(upload.filename or "").suffix.lower()
            fmt = (request.form.get("format") or ("vtt" if suffix == ".vtt" else "srt")).lower()
            if fmt not in {"srt", "vtt"}: raise ClipError("Only SRT and WebVTT files are supported")
            text_value = upload.stream.read(2_000_001).decode("utf-8-sig")
            segments = parse_caption_text(text_value, clip.get("duration", 0), fmt)
            current = state["clip_states"][asset.clip_id].get("captions", {}).get("segments", [])
            return jsonify({"segments": segments, "count": len(segments), "requires_confirmation": bool(current), "revision": state["clip_states"][asset.clip_id].get("revision", 0)})
        except (ClipError, UnicodeDecodeError, ValueError) as exc: return jsonify({"error": str(exc)}), 400

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>/trim")
    def get_trim_state(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); _, clip, state = subtitle_state(project_id, asset); entry = state["clip_states"][asset.clip_id]
            duration = float(clip.get("duration") or 0); trim = entry.get("trim") or {"start": 0, "end": duration}
            # Legacy editing-state.v1 entries sometimes stored generated-clip source offsets.
            # Trim Studio is asset-relative; normalize only values that cannot fit this asset.
            if float(trim.get("start", 0)) < 0 or float(trim.get("end", duration)) > duration + .001 or float(trim.get("end", 0)) <= float(trim.get("start", 0)):
                trim = {"start": 0, "end": duration}
            return jsonify({"asset": asset.to_dict(), "revision": entry.get("revision", 0), "duration": duration, "trim": trim, "projected_captions": project_segments_to_trim(entry.get("captions", {}).get("segments", []), trim.get("start", 0), trim.get("end", duration))})
        except (ClipError, ValueError, TypeError) as exc: return jsonify({"error": str(exc)}), 400

    @app.patch("/api/studios/projects/<project_id>/assets/<asset_id>/trim")
    def save_trim_state(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); payload = request.get_json(silent=True) or {}; expected = int(payload.get("revision", -1)); trim = payload.get("trim") or {}
            with app.subtitle_jobs_lock:
                snapshot, clip, state = subtitle_state(project_id, asset); entry = state["clip_states"][asset.clip_id]
                if expected != int(entry.get("revision", 0)): return jsonify({"error": "Trim revision conflict", "revision": entry.get("revision", 0)}), 409
                updated = update_editing_clip(state, asset.clip_id, {"trim": trim}, clip.get("duration", 0)); app.job_manager._update(project_id, editing_state=updated); saved = updated["clip_states"][asset.clip_id]
            return jsonify({"status": "saved", "revision": saved["revision"], "trim": saved["trim"]})
        except (ClipError, ValueError, TypeError) as exc: return jsonify({"error": str(exc)}), 400

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>/layout")
    def get_layout_state(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id, asset_id); _, clip, state=subtitle_state(project_id, asset); entry=state["clip_states"][asset.clip_id]
            settings=validate_layout_settings(entry.get("layout") or {"aspect_ratio":"9:16","framing":"fit","background":"black"}, clip.get("width"), clip.get("height"))
            return jsonify({"asset":asset.to_dict(),"revision":entry.get("revision",0),"layout":settings})
        except (ClipError, ValueError, TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.patch("/api/studios/projects/<project_id>/assets/<asset_id>/layout")
    def save_layout_state(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id, asset_id); payload=request.get_json(silent=True) or {}; expected=int(payload.get("revision",-1));
            with app.subtitle_jobs_lock:
                snapshot, clip, state=subtitle_state(project_id, asset); entry=state["clip_states"][asset.clip_id]
                if expected != int(entry.get("revision",0)): return jsonify({"error":"Layout revision conflict","revision":entry.get("revision",0)}),409
                settings=validate_layout_settings(payload.get("layout") or {}, clip.get("width"), clip.get("height")); updated=update_editing_clip(state,asset.clip_id,{"layout":settings},clip.get("duration",0)); app.job_manager._update(project_id,editing_state=updated); saved=updated["clip_states"][asset.clip_id]
            return jsonify({"status":"saved","revision":saved["revision"],"layout":saved["layout"]})
        except (ClipError, ValueError, TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.post("/api/studios/projects/<project_id>/assets/<asset_id>/layout/render")
    def render_layout_asset(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id, asset_id); snapshot, clip, state=subtitle_state(project_id, asset); entry=state["clip_states"][asset.clip_id]
            settings=validate_layout_settings(entry.get("layout") or {"aspect_ratio":"9:16","framing":"fit","background":"black"}, clip.get("width"), clip.get("height"))
            media_root=project_media_root(app,snapshot); relative=asset.media_relative_path.split("/",1)[1] if asset.media_relative_path.startswith(("project/","job/")) else asset.media_relative_path; source=safe_child(media_root,relative)
            if not source.is_file(): raise ClipError("Selected media is no longer available")
            output_root=safe_child(media_root,"edited"); output_root.mkdir(parents=True,exist_ok=True); stem=Path(asset.filename).stem; version=2
            while (output_root/f"{stem}_layout_v{version:02d}.mp4").exists(): version+=1
            filename=f"{stem}_layout_v{version:02d}.mp4"; output=output_root/filename; rendered,checked=render_layout(source,output,settings,clip.get("width"),clip.get("height"))
            meta=metadata_summary(rendered); media_path=f"project/edited/{filename}" if snapshot.get("project_output_dir") else f"edited/{filename}"; record={**clip,**meta,"filename":filename,"title":f"{clip.get('title') or stem} · Layout {checked['aspect_ratio']}","source_filename":asset.filename,"source_asset_id":asset.asset_id,"source_start":asset.source_start,"source_end":asset.source_end,"media_url":f"/media/{project_id}/{media_path}","clip_id":uuid.uuid4().hex,"asset_revision":"layout"+uuid.uuid4().hex[:10],"trash_item_id":app.trash_storage._item_id(project_id,filename)}
            edited=list(snapshot.get("edited_clips") or []); edited.append(record); histories=list(snapshot.get("export_records") or []); histories.append({"kind":"layout-render","created_at":utc_now(),"source_asset_id":asset.asset_id,"filename":filename,"settings":checked}); app.job_manager._update(project_id,edited_clips=edited,export_records=histories)
            return jsonify({"status":"completed","asset":{"filename":filename,"media_url":record["media_url"],"duration":meta["duration"],"width":meta["width"],"height":meta["height"]},"layout":checked})
        except (ClipError, OSError, ValueError, TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>/visual")
    def get_visual_state(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); _, clip, state = subtitle_state(project_id, asset); entry = state["clip_states"][asset.clip_id]
            return jsonify({"asset": asset.to_dict(), "revision": entry.get("revision", 0), "visual": validate_visual_settings(entry.get("visual"))})
        except (ClipError, ValueError, TypeError) as exc: return jsonify({"error": str(exc)}), 400

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>/rights")
    def get_rights_state(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id,asset_id); _,clip,state=subtitle_state(project_id,asset); entry=state["clip_states"][asset.clip_id]; return jsonify({"revision":entry.get("revision",0),"rights":entry.get("rights") or {"status":"Unverified"}})
        except (ClipError,ValueError,TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>/publishing")
    def get_publishing_state(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id,asset_id); _,_,state=subtitle_state(project_id,asset); entry=state["clip_states"][asset.clip_id]
            return jsonify({"revision":entry.get("revision",0),"publishing":entry.get("publishing") or {}})
        except (ClipError,ValueError,TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.patch("/api/studios/projects/<project_id>/assets/<asset_id>/publishing")
    def save_publishing_state(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id,asset_id); payload=request.get_json(silent=True) or {}
            with app.subtitle_jobs_lock:
                _,clip,state=subtitle_state(project_id,asset); entry=state["clip_states"][asset.clip_id]
                if int(payload.get("revision",-1))!=int(entry.get("revision",0)): return jsonify({"error":"Publishing revision conflict","revision":entry.get("revision",0)}),409
                publishing=payload.get("publishing") or {}
                saved=update_editing_clip(state,asset.clip_id,{"publishing":publishing},clip.get("duration",0)); app.job_manager._update(project_id,editing_state=saved); result=saved["clip_states"][asset.clip_id]
            return jsonify({"status":"saved","revision":result["revision"],"publishing":result["publishing"]})
        except (ClipError,ValueError,TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.post("/api/studios/projects/<project_id>/watermarks/import")
    def import_watermark(project_id):
        snapshot=app.job_manager.snapshot(project_id)
        if snapshot is None: return jsonify({"error":"Project not found"}),404
        upload=request.files.get("file"); suffix=Path(upload.filename or "").suffix.lower() if upload else ""
        if not upload or suffix not in {".png",".jpg",".jpeg"}: return jsonify({"error":"Choose a PNG or JPEG watermark"}),400
        root=safe_child(project_media_root(app,snapshot),"watermarks"); root.mkdir(parents=True,exist_ok=True); image_id=uuid.uuid4().hex; filename=image_id+suffix; target=safe_child(root,filename); upload.save(target)
        try:
            probe=probe_media(target); stream=next((s for s in probe.get("streams") or [] if s.get("codec_type")=="video"),None)
            if not stream: raise ClipError("Watermark image could not be decoded")
            record={"image_id":image_id,"filename":upload.filename,"relative_path":f"watermarks/{filename}","media_url":f"/media/{project_id}/project/watermarks/{filename}","width":int(stream.get("width") or 0),"height":int(stream.get("height") or 0),"rights":{"status":"Unverified"}}
            images=list(snapshot.get("watermark_assets") or []);images.append(record);app.job_manager._update(project_id,watermark_assets=images)
            return jsonify({"status":"imported","image":record}),201
        except Exception as exc: target.unlink(missing_ok=True); return jsonify({"error":str(exc)}),400

    @app.patch("/api/studios/projects/<project_id>/assets/<asset_id>/rights")
    def save_rights_state(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id,asset_id); payload=request.get_json(silent=True) or {}
            with app.subtitle_jobs_lock:
                _,clip,state=subtitle_state(project_id,asset); entry=state["clip_states"][asset.clip_id]
                if int(payload.get("revision",-1))!=int(entry.get("revision",0)): return jsonify({"error":"Rights revision conflict","revision":entry.get("revision",0)}),409
                rights=payload.get("rights") or {}; status=str(rights.get("status","Unverified")); allowed={"Unverified","User-owned","Permission documented","License documented","Restricted","Review required"}
                if status not in allowed: raise ValueError("Unsupported rights status")
                saved=update_editing_clip(state,asset.clip_id,{"rights":{**rights,"status":status}},clip.get("duration",0)); app.job_manager._update(project_id,editing_state=saved); result=saved["clip_states"][asset.clip_id]
            return jsonify({"status":"saved","revision":result["revision"],"rights":result["rights"]})
        except (ClipError,ValueError,TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.patch("/api/studios/projects/<project_id>/assets/<asset_id>/visual")
    def save_visual_state(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); payload = request.get_json(silent=True) or {}
            with app.subtitle_jobs_lock:
                snapshot, clip, state = subtitle_state(project_id, asset); entry = state["clip_states"][asset.clip_id]
                if int(payload.get("revision", -1)) != int(entry.get("revision", 0)): return jsonify({"error": "Visual revision conflict", "revision": entry.get("revision", 0)}), 409
                updated = update_editing_clip(state, asset.clip_id, {"visual": validate_visual_settings(payload.get("visual"))}, clip.get("duration", 0)); app.job_manager._update(project_id, editing_state=updated); saved = updated["clip_states"][asset.clip_id]
            return jsonify({"status": "saved", "revision": saved["revision"], "visual": saved["visual"]})
        except (ClipError, ValueError, TypeError) as exc: return jsonify({"error": str(exc)}), 400

    @app.post("/api/studios/projects/<project_id>/assets/<asset_id>/visual/render")
    def render_visual_asset(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); snapshot, clip, state = subtitle_state(project_id, asset); entry = state["clip_states"][asset.clip_id]; settings = validate_visual_settings(entry.get("visual"))
            media_root = project_media_root(app, snapshot); relative = asset.media_relative_path.split("/", 1)[1] if asset.media_relative_path.startswith(("project/", "job/")) else asset.media_relative_path; source = safe_child(media_root, relative)
            if not source.is_file(): raise ClipError("Selected media is no longer available")
            output_root = safe_child(media_root, "edited"); output_root.mkdir(parents=True, exist_ok=True); stem = Path(asset.filename).stem; version = 2
            while (output_root / f"{stem}_visual_v{version:02d}.mp4").exists(): version += 1
            filename = f"{stem}_visual_v{version:02d}.mp4"; rendered, checked = render_visual(source, output_root / filename, settings, clip.get("duration"), watermark_root=media_root); meta = metadata_summary(rendered); media_path = f"project/edited/{filename}" if snapshot.get("project_output_dir") else f"edited/{filename}"
            record = {**clip, **meta, "filename": filename, "title": f"{clip.get('title') or stem} · Visual", "source_filename": asset.filename, "source_asset_id": asset.asset_id, "media_url": f"/media/{project_id}/{media_path}", "clip_id": uuid.uuid4().hex, "asset_revision": "visual" + uuid.uuid4().hex[:10], "trash_item_id": app.trash_storage._item_id(project_id, filename)}
            edited = list(snapshot.get("edited_clips") or []); edited.append(record); histories = list(snapshot.get("export_records") or []); histories.append({"kind": "visual-render", "created_at": utc_now(), "source_asset_id": asset.asset_id, "filename": filename, "settings": checked, "revision": entry.get("revision", 0)}); app.job_manager._update(project_id, edited_clips=edited, export_records=histories)
            return jsonify({"status": "completed", "asset": {"filename": filename, "media_url": record["media_url"], "duration": meta["duration"], "width": meta["width"], "height": meta["height"]}, "visual": checked})
        except (ClipError, OSError, ValueError, TypeError) as exc: return jsonify({"error": str(exc)}), 400

    @app.post("/api/studios/projects/<project_id>/assets/<asset_id>/export")
    def export_studio_asset(project_id, asset_id):
        return combined_export(project_id, asset_id)
        try:
            asset = subtitle_asset(project_id, asset_id); snapshot, clip, state = subtitle_state(project_id, asset); payload = request.get_json(silent=True) or {}; entry = state["clip_states"][asset.clip_id]
            media_root = project_media_root(app, snapshot); relative = asset.media_relative_path.split("/", 1)[1] if asset.media_relative_path.startswith(("project/", "job/")) else asset.media_relative_path; source = safe_child(media_root, relative)
            if not source.is_file(): raise ClipError("Selected media is no longer available")
            output_root = safe_child(media_root, "exports"); output_root.mkdir(parents=True, exist_ok=True); requested = secure_filename(str(payload.get("filename") or f"{Path(asset.filename).stem}-export.mp4"));
            if not requested.lower().endswith(".mp4"): requested += ".mp4"
            stem = Path(requested).stem; filename = requested; version = 2
            while (output_root / filename).exists(): filename = f"{stem}_v{version:02d}.mp4"; version += 1
            source_for_export = source; temporary = None
            if payload.get("apply_visual", True):
                visual = validate_visual_settings(entry.get("visual")); fd, temp_path = tempfile.mkstemp(prefix="visual-export-", suffix=".mp4", dir=str(output_root)); os.close(fd); temporary = Path(temp_path); temporary.unlink(missing_ok=True); render_visual(source, temporary, visual, clip.get("duration")); source_for_export = temporary
            resolution = str(payload.get("resolution") or "original"); scale = {"1080x1920":"scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black", "1920x1080":"scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:black", "1080x1080":"scale=1080:1080:force_original_aspect_ratio=decrease,pad=1080:1080:(ow-iw)/2:(oh-ih)/2:black", "1080x1350":"scale=1080:1350:force_original_aspect_ratio=decrease,pad=1080:1350:(ow-iw)/2:(oh-ih)/2:black"}.get(resolution)
            command=["ffmpeg","-hide_banner","-loglevel","error","-y","-i",str(source_for_export)]
            if scale: command += ["-vf",scale]
            fps = str(payload.get("fps") or "original");
            if fps != "original": command += ["-r", fps]
            quality = {"high":"18","small":"26","balanced":"22"}.get(str(payload.get("quality") or "balanced"),"22")
            command += ["-map","0:v:0","-map","0:a?","-c:v","libx264","-crf",quality,"-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",str(output_root / filename)]
            result = subprocess.run(command,capture_output=True,text=True,check=False)
            if result.returncode: raise ClipError(result.stderr.strip() or "Export failed")
            meta=metadata_summary(output_root / filename); media_path=f"project/exports/{filename}" if snapshot.get("project_output_dir") else f"exports/{filename}"; record={**clip,**meta,"filename":filename,"title":f"{clip.get('title') or Path(asset.filename).stem} · Export","source_filename":asset.filename,"source_asset_id":asset.asset_id,"media_url":f"/media/{project_id}/{media_path}","clip_id":uuid.uuid4().hex,"asset_revision":"export"+uuid.uuid4().hex[:10],"trash_item_id":app.trash_storage._item_id(project_id,filename)}
            edited=list(snapshot.get("edited_clips") or []); edited.append(record); histories=list(snapshot.get("export_records") or []); histories.append({"kind":"export","created_at":utc_now(),"source_asset_id":asset.asset_id,"filename":filename,"revision":entry.get("revision",0),"settings":payload}); app.job_manager._update(project_id,edited_clips=edited,export_records=histories)
            return jsonify({"status":"completed","asset":record,"manifest":{"source_asset_id":asset.asset_id,"revision":entry.get("revision",0),"settings":payload}})
        except (ClipError,OSError,ValueError,TypeError) as exc: return jsonify({"error":str(exc)}),400
        finally:
            if 'temporary' in locals() and temporary: Path(temporary).unlink(missing_ok=True)

    @app.post("/api/studios/projects/<project_id>/assets/<asset_id>/combined-export")
    def combined_export(project_id, asset_id):
        try:
            asset=subtitle_asset(project_id,asset_id); snapshot,clip,state=subtitle_state(project_id,asset); payload=request.get_json(silent=True) or {}; entry=state["clip_states"][asset.clip_id]
            media_root=project_media_root(app,snapshot); relative=asset.media_relative_path.split("/",1)[1] if asset.media_relative_path.startswith(("project/","job/")) else asset.media_relative_path; source=safe_child(media_root,relative)
            if not source.is_file(): raise ClipError("Selected media is no longer available")
            include={key:bool(payload.get("include_"+key, True)) for key in ("trim","layout","visual","subtitles","audio")}; root=safe_child(media_root,"exports"); root.mkdir(parents=True,exist_ok=True); name=secure_filename(str(payload.get("filename") or f"{Path(asset.filename).stem}-export.mp4")); name=name if name.lower().endswith(".mp4") else name+".mp4"; stem=Path(name).stem; version=2
            while (root/name).exists(): name=f"{stem}_v{version:02d}.mp4"; version+=1
            physical=source; probe=probe_media(source); video=next(stream for stream in probe["streams"] if stream.get("codec_type")=="video"); duration=float((probe.get("format") or {}).get("duration") or clip.get("duration") or 0)
            audio_assets=[]
            for item in snapshot.get("audio_assets") or []:
                path=safe_child(media_root,Path("audio")/str(item.get("stored_filename")))
                if path.is_file(): audio_assets.append({**item,"path":str(path)})
            visual_state={"trim":entry.get("trim"),"layout":entry.get("layout"),"visual":entry.get("visual"),"captions":entry.get("captions"),"audio":entry.get("audio")}; rendered,manifest=render_combined(physical,root/name,visual_state,duration,video.get("width"),video.get("height"),audio_assets,include,watermark_root=media_root); manifest["rights"]=entry.get("rights") or {"status":"Unverified"}; manifest["publishing"]=entry.get("publishing") or {}; manifest["source_components"]={"video":asset.asset_id,"audio":[item.get("audio_asset_id") for item in audio_assets]}; meta=metadata_summary(rendered); media_path=f"project/exports/{name}" if snapshot.get("project_output_dir") else f"exports/{name}"; record={**clip,**meta,"filename":name,"title":f"{clip.get('title') or Path(asset.filename).stem} · Final Export","source_filename":asset.filename,"source_asset_id":asset.asset_id,"media_url":f"/media/{project_id}/{media_path}","clip_id":uuid.uuid4().hex,"asset_revision":"combined"+uuid.uuid4().hex[:10],"trash_item_id":app.trash_storage._item_id(project_id,name)}; histories=list(snapshot.get("export_records") or []); histories.append({"kind":"combined-export","created_at":utc_now(),"source_asset_id":asset.asset_id,"filename":name,"revision":entry.get("revision",0),"manifest":manifest}); app.job_manager._update(project_id,edited_clips=list(snapshot.get("edited_clips") or [])+[record],export_records=histories); return jsonify({"status":"completed","asset":record,"manifest":manifest,"revision":entry.get("revision",0)})
        except (ClipError,OSError,ValueError,TypeError) as exc: return jsonify({"error":str(exc)}),400

    @app.get("/api/studios/projects/<project_id>/assets/<asset_id>/audio")
    def get_audio_state(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); _, clip, state = subtitle_state(project_id, asset)
            entry = state["clip_states"][asset.clip_id]; settings = validate_audio_state(entry.get("audio"), float(clip.get("duration") or 0))
            return jsonify({"asset": asset.to_dict(), "revision": entry.get("revision", 0), "duration": float(clip.get("duration") or 0), "audio": settings})
        except (ClipError, ValueError, TypeError) as exc: return jsonify({"error": str(exc)}), 400

    @app.patch("/api/studios/projects/<project_id>/assets/<asset_id>/audio")
    def save_audio_state(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); payload = request.get_json(silent=True) or {}
            with app.subtitle_jobs_lock:
                snapshot, clip, state = subtitle_state(project_id, asset); entry = state["clip_states"][asset.clip_id]
                if int(payload.get("revision", -1)) != int(entry.get("revision", 0)): return jsonify({"error": "Audio revision conflict", "revision": entry.get("revision", 0)}), 409
                settings = validate_audio_state(payload.get("audio"), float(clip.get("duration") or 0))
                updated = update_editing_clip(state, asset.clip_id, {"audio": settings}, clip.get("duration", 0)); app.job_manager._update(project_id, editing_state=updated)
                saved = updated["clip_states"][asset.clip_id]
            return jsonify({"status": "saved", "revision": saved["revision"], "audio": saved["audio"]})
        except (ClipError, ValueError, TypeError) as exc: return jsonify({"error": str(exc)}), 400

    @app.post("/api/studios/projects/<project_id>/assets/<asset_id>/audio/render")
    def render_audio_asset(project_id, asset_id):
        try:
            asset = subtitle_asset(project_id, asset_id); snapshot, clip, state = subtitle_state(project_id, asset); entry = state["clip_states"][asset.clip_id]
            settings = validate_audio_state(entry.get("audio"), float(clip.get("duration") or 0)); media_root = project_media_root(app, snapshot)
            relative = asset.media_relative_path.split("/", 1)[1] if asset.media_relative_path.startswith(("project/", "job/")) else asset.media_relative_path
            source = safe_child(media_root, relative)
            if not source.is_file(): raise ClipError("Selected media is no longer available")
            output_root = safe_child(media_root, "edited"); output_root.mkdir(parents=True, exist_ok=True); stem = Path(asset.filename).stem; version = 2
            while (output_root / f"{stem}_audio_v{version:02d}.mp4").exists(): version += 1
            filename = f"{stem}_audio_v{version:02d}.mp4"
            audio_assets = []
            for item in snapshot.get("audio_assets") or []:
                audio_path = safe_child(project_media_root(app, snapshot), Path("audio") / str(item.get("stored_filename")))
                if audio_path.is_file(): audio_assets.append({**item, "path": str(audio_path)})
            rendered, checked = render_multitrack(source, output_root / filename, settings, float(clip.get("duration") or 0), audio_assets); meta = metadata_summary(rendered)
            media_path = f"project/edited/{filename}" if snapshot.get("project_output_dir") else f"edited/{filename}"
            record = {**clip, **meta, "filename": filename, "title": f"{clip.get('title') or stem} · Audio", "source_filename": asset.filename, "source_asset_id": asset.asset_id, "media_url": f"/media/{project_id}/{media_path}", "clip_id": uuid.uuid4().hex, "asset_revision": "audio" + uuid.uuid4().hex[:10], "trash_item_id": app.trash_storage._item_id(project_id, filename)}
            edited = list(snapshot.get("edited_clips") or []); edited.append(record); histories = list(snapshot.get("export_records") or []); histories.append({"kind": "audio-render", "created_at": utc_now(), "source_asset_id": asset.asset_id, "filename": filename, "settings": checked}); app.job_manager._update(project_id, edited_clips=edited, export_records=histories)
            return jsonify({"status": "completed", "asset": {"filename": filename, "media_url": record["media_url"], "duration": meta["duration"], "width": meta["width"], "height": meta["height"]}, "audio": checked})
        except (ClipError, OSError, ValueError, TypeError) as exc: return jsonify({"error": str(exc)}), 400

    def run_subtitle_transcription(job_id, project_id, asset_id, language, revision):
        try:
            asset = subtitle_asset(project_id, asset_id); snapshot = app.job_manager.snapshot(project_id) or app.job_manager.snapshot(asset.job_id)
            if snapshot is None: raise ClipError("Selected project is no longer available")
            media_root = project_media_root(app, snapshot); relative = asset.media_relative_path.split("/", 1)[1] if asset.media_relative_path.startswith(("project/", "job/")) else asset.media_relative_path; media = safe_child(media_root, relative)
            if not media.is_file(): raise ClipError("Selected video is no longer available")
            with tempfile.TemporaryDirectory(prefix="subtitle-transcription-") as work:
                transcript = transcribe_asset(media, Path(work), language=language, timeout=180)
            with app.subtitle_jobs_lock:
                snapshot, clip, state = subtitle_state(project_id, asset); current = state["clip_states"][asset.clip_id].get("revision", 0)
                app.subtitle_jobs[job_id].update({"status": "completed", "result": transcript, "stale": current != revision, "asset_id": asset_id})
        except Exception as exc:
            with app.subtitle_jobs_lock: app.subtitle_jobs[job_id].update({"status": "failed", "error": str(exc)})

    @app.post("/api/studios/projects/<project_id>/assets/<asset_id>/transcription")
    def start_subtitle_transcription(project_id, asset_id):
        payload=request.get_json(silent=True) or {}; language=str(payload.get("language") or "auto")
        try:
            asset=subtitle_asset(project_id, asset_id); snapshot, clip, state=subtitle_state(project_id, asset); entry=state["clip_states"][asset.clip_id]; existing=entry.get("captions", {}).get("segments", [])
            if existing and payload.get("confirm_replace") is not True: return jsonify({"error":"Existing subtitles require explicit replacement confirmation","requires_confirmation":True,"revision":entry.get("revision",0)}),409
            key=f"{project_id}:{asset_id}";
            with app.subtitle_jobs_lock:
                active=next((item for item in app.subtitle_jobs.values() if item.get("key")==key and item.get("status") in {"queued","processing"}),None)
                if active: return jsonify({"job": active}), 202
                job_id=uuid.uuid4().hex; job={"id":job_id,"key":key,"project_id":project_id,"asset_id":asset_id,"revision":entry.get("revision",0),"status":"queued","language":language}; app.subtitle_jobs[job_id]=job
                threading.Thread(target=lambda: (app.subtitle_jobs[job_id].update({"status":"processing"}), run_subtitle_transcription(job_id,project_id,asset_id,language,entry.get("revision",0))), daemon=True).start()
            return jsonify({"job":job}),202
        except ClipError as exc:return jsonify({"error":str(exc)}),404

    @app.get("/api/studios/transcription/<job_id>")
    def subtitle_transcription_status(job_id):
        with app.subtitle_jobs_lock: job=app.subtitle_jobs.get(job_id)
        return (jsonify(job) if job else (jsonify({"error":"Transcription job not found"}),404))

    @app.post("/api/studios/transcription/<job_id>/apply")
    def apply_subtitle_transcription(job_id):
        with app.subtitle_jobs_lock: job=app.subtitle_jobs.get(job_id)
        if not job:return jsonify({"error":"Transcription job not found"}),404
        if job.get("status")!="completed":return jsonify({"error":"Transcription is not complete"}),409
        if job.get("stale"):return jsonify({"error":"Subtitle state changed while transcription was running; review before applying"}),409
        try:
            asset=subtitle_asset(job["project_id"],job["asset_id"]); snapshot,clip,state=subtitle_state(job["project_id"],asset); entry=state["clip_states"][asset.clip_id]
            with app.subtitle_jobs_lock:
                if entry.get("revision")!=job.get("revision"):return jsonify({"error":"Subtitle revision conflict"}),409
                segments=[{**item,"origin":"automatic","coordinate_space":"asset-relative"} for item in job["result"].get("segments",[])]; updated=update_editing_clip(state,asset.clip_id,{"captions":{"segments":segments,"coordinate_space":"asset-relative","provenance":{"engine":job["result"].get("engine"),"model":job["result"].get("model"),"language":job["result"].get("language")}}},clip.get("duration",0)); app.job_manager._update(job["project_id"],editing_state=updated); job["applied"]=True; return jsonify({"status":"applied","revision":updated["clip_states"][asset.clip_id]["revision"],"captions":updated["clip_states"][asset.clip_id]["captions"]})
        except (ClipError, ValueError) as exc:return jsonify({"error":str(exc)}),400

    @app.get("/api/videos")
    def existing_videos():
        videos = []
        for path in sorted(app.config["INPUT_DIR"].iterdir()):
            if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            try:
                videos.append({"id": video_identifier(app.config["SECRET_KEY"], path), **metadata_summary(path)})
            except ClipError:
                continue
        return jsonify({"videos": videos})

    @app.post("/api/jobs")
    def create_job():
        usage = shutil.disk_usage(app.config["INPUT_DIR"])
        if usage.free < app.config["MIN_FREE_BYTES"]:
            return jsonify({"error": "Not enough free disk space for a new job"}), 507
        upload = request.files.get("file")
        url = (request.form.get("url") or "").strip()
        existing_id = (request.form.get("existing_id") or "").strip()
        source_count = sum(bool(value) for value in (upload, url, existing_id))
        if source_count != 1:
            return jsonify({"error": "Choose one local file, existing video, or authorized URL"}), 400
        try:
            max_clips = int(request.form.get("max_clips", "5"))
            min_duration = float(request.form.get("min_duration", "3"))
            max_duration = float(request.form.get("max_duration", "8"))
            mode = (request.form.get("mode") or "basic").strip().lower()
            captions_enabled = (request.form.get("captions_enabled") or "").strip().lower() in {"1", "true", "on", "yes"}
            framing_mode = (request.form.get("framing_mode") or "auto_smart").strip().lower()
            layout_mode = validate_layout_mode(request.form.get("layout_mode") or "solo_focus")
            if max_clips < 1 or min_duration <= 0 or max_duration < min_duration or mode not in {"basic", "smart"} or framing_mode not in {"auto_smart", "full_content", "smart", "blur_background", "solid_background", "center", "storytelling"}:
                raise ValueError
        except (ValueError, ClipError) as exc:
            return jsonify({"error": str(exc) if isinstance(exc, ClipError) else "Invalid clip count or duration controls"}), 400
        if upload:
            filename = secure_filename(upload.filename or "")
            if not filename or Path(filename).suffix.lower() not in VIDEO_EXTENSIONS:
                return jsonify({"error": "Choose a supported video file"}), 400
            staging = app.config["STAGING_DIR"] / "uploads"
            staging.mkdir(parents=True, exist_ok=True)
            saved = staging / f"{uuid.uuid4().hex}_{filename}"
            upload.save(saved)
            source = {"kind": "file", "path": str(saved), "filename": filename}
        elif existing_id:
            try:
                existing = resolve_managed_video(app, existing_id)
            except ClipError as exc:
                return jsonify({"error": str(exc)}), 400
            source = {"kind": "existing", "video_id": existing_id, "filename": existing.name}
        else:
            source = {"kind": "url", "url": url}
        project_name_value = str(request.form.get("project_name", "")).strip()
        if len(project_name_value) > 120:
            return jsonify({"error": "Project name is too long"}), 400
        storytelling = {}
        if request.form.get("storytelling_config"):
            try: storytelling = json.loads(request.form.get("storytelling_config"))
            except json.JSONDecodeError: return jsonify({"error": "Invalid storytelling configuration"}), 400
            if not isinstance(storytelling, dict): return jsonify({"error": "Invalid storytelling configuration"}), 400
        source.update({"max_clips": max_clips, "min_duration": min_duration, "max_duration": max_duration, "mode": mode, "captions_enabled": captions_enabled, "framing_mode": framing_mode, "layout_mode": layout_mode, "storytelling": storytelling, "project_name": project_name_value})
        try:
            job = app.job_manager.submit(source)
        except Exception:
            if upload:
                saved.unlink(missing_ok=True)
            raise
        return jsonify({"job": public_job(job)}), 202

    @app.get("/api/jobs")
    def jobs():
        visible = []
        for job in app.job_manager.all_jobs():
            if job.get("project_trashed") or job.get("project_deleted") or app.trash_storage.project_is_trashed(job.get("id")):
                continue
            item = public_job(job)
            item["project_deletion"] = app.trash_storage.project_deletion(job)
            visible.append(item)
        return jsonify({"jobs": visible})

    @app.post("/api/projects/<project_id>/rename")
    def rename_project(project_id):
        payload = request.get_json(silent=True) or {}
        value = str(payload.get("name", "")).strip()
        job = next((item for item in app.job_manager.all_jobs() if hashlib.sha256(f"project:{item.get('id')}".encode()).hexdigest()[:32] == project_id), None)
        if job is None:
            return jsonify({"error": "Project not found"}), 404
        if not value or len(value) > 120:
            return jsonify({"error": "Enter a project name between 1 and 120 characters"}), 400
        display, _ = project_name(value, "", "", job["id"])
        app.job_manager._update(job["id"], project_display_name=display)
        current = app.job_manager.snapshot(job["id"])
        if current.get("project_output_dir"):
            manifest_path = Path(current["project_output_dir"]) / "metadata" / "project.json"
            if manifest_path.is_file():
                manifest = json.loads(manifest_path.read_text(encoding="utf-8")); manifest["project_display_name"] = display; atomic_json(manifest_path, manifest)
        return jsonify({"project_display_name": display, "project_id": project_id})

    @app.post("/api/projects/<project_id>/clips/<clip_id>/rename")
    def rename_clip(project_id, clip_id):
        value = str((request.get_json(silent=True) or {}).get("name", "")).strip()
        job = next((item for item in app.job_manager.all_jobs() if hashlib.sha256(f"project:{item.get('id')}".encode()).hexdigest()[:32] == project_id), None)
        if job is None:
            return jsonify({"error": "Project not found"}), 404
        if not value or len(value) > 80:
            return jsonify({"error": "Enter a clip name between 1 and 80 characters"}), 400
        target = next((clip for clip in job.get("clips", []) if clip.get("clip_id") == clip_id or hashlib.sha256(f"clip:{job['id']}:{clip.get('filename')}".encode()).hexdigest()[:32] == clip_id), None)
        if target is None:
            return jsonify({"error": "Clip not found"}), 404
        display = project_name(value, "", "", job["id"])[0]
        updated = [{**clip, "title": display} if clip is target else clip for clip in job.get("clips", [])]
        app.job_manager._update(job["id"], clips=updated)
        current = app.job_manager.snapshot(job["id"])
        if current.get("project_output_dir"):
            manifest_path = Path(current["project_output_dir"]) / "metadata" / "project.json"
            if manifest_path.is_file():
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                for item in manifest.get("clips", []):
                    if item.get("clip_id") == clip_id: item["display_name"] = display
                atomic_json(manifest_path, manifest)
        return jsonify({"clip_id": clip_id, "title": display})

    @app.post("/api/projects/<project_id>/open-folder")
    def open_project_folder(project_id):
        job = next((item for item in app.job_manager.all_jobs() if hashlib.sha256(f"project:{item.get('id')}".encode()).hexdigest()[:32] == project_id), None)
        if job is None:
            return jsonify({"error": "Project not found"}), 404
        folder = project_media_root(app, job)
        root = Path(app.config["PROJECTS_DIR"]).resolve()
        if folder != root and root not in folder.parents:
            return jsonify({"error": "Project folder is outside approved output storage"}), 409
        if not folder.is_dir():
            return jsonify({"error": "Project output folder is not available"}), 409
        try:
            os.startfile(str(folder))
        except (OSError, AttributeError) as exc:
            return jsonify({"error": f"File Explorer could not be opened: {exc}"}), 409
        return jsonify({"opened": True})

    @app.get("/api/storage/summary")
    def storage_summary():
        return jsonify(app.trash_storage.storage_summary())

    @app.get("/api/trash")
    def trash_list():
        return jsonify({"items": [item for item in app.trash_storage.list_trash() if item.get("type") != "project"]})

    @app.post("/api/trash/move")
    def trash_move():
        payload = request.get_json(silent=True) or {}
        ids = payload.get("item_ids", [payload.get("item_id")])
        if not isinstance(ids, list) or not ids or any(not isinstance(item, str) for item in ids):
            return jsonify({"error": "Provide generated reel item IDs"}), 400
        results = []
        for item_id in dict.fromkeys(ids):
            try: results.append({"item_id": item_id, "ok": True, "item": app.trash_storage.move_to_trash(item_id)})
            except (ClipError, OSError) as exc: results.append({"item_id": item_id, "ok": False, "error": str(exc)})
        return jsonify({"results": results}), (200 if all(item["ok"] for item in results) else 207)

    @app.get("/api/trash/projects")
    def trash_projects():
        return jsonify({"items": [app.trash_storage._public(item) for item in app.trash_storage._records() if item.get("type") == "project"]})

    @app.post("/api/trash/projects/move")
    def trash_project_move():
        try:
            return jsonify({"item": app.trash_storage.move_project_to_trash((request.get_json(silent=True) or {}).get("project_id", ""))})
        except (ClipError, OSError) as exc:
            return jsonify({"error": str(exc)}), 409

    @app.post("/api/trash/projects/restore")
    def trash_project_restore():
        try:
            return jsonify({"item": app.trash_storage.restore_project_from_trash((request.get_json(silent=True) or {}).get("trash_id", ""))})
        except (ClipError, OSError) as exc:
            return jsonify({"error": str(exc)}), 409

    @app.post("/api/trash/projects/permanent-delete")
    def trash_project_delete():
        payload = request.get_json(silent=True) or {}
        if payload.get("confirmed") is not True:
            return jsonify({"error": "Permanent project deletion requires confirmed=true"}), 400
        try:
            return jsonify(app.trash_storage.permanently_delete_project(payload.get("trash_id", ""), True))
        except (ClipError, OSError) as exc:
            return jsonify({"error": str(exc)}), 409

    @app.post("/api/trash/restore")
    def trash_restore():
        payload = request.get_json(silent=True) or {}
        try: return jsonify({"item": app.trash_storage.restore_from_trash(payload.get("trash_id", ""))})
        except (ClipError, OSError) as exc: return jsonify({"error": str(exc)}), 409

    @app.post("/api/trash/permanent-delete")
    def trash_delete():
        payload = request.get_json(silent=True) or {}
        if payload.get("confirmed") is not True:
            return jsonify({"error": "Permanent delete requires confirmed=true"}), 400
        try: return jsonify(app.trash_storage.permanently_delete(payload.get("trash_id", ""), True))
        except (ClipError, OSError) as exc: return jsonify({"error": str(exc)}), 409

    @app.post("/api/trash/bulk-permanent-delete")
    def trash_bulk_delete():
        payload = request.get_json(silent=True) or {}
        try:
            result = app.trash_storage.bulk_permanently_delete(payload.get("trash_ids"), payload.get("confirmed") is True)
            return jsonify(result), 207 if result.get("partial") else 200
        except (ClipError, OSError) as exc:
            return jsonify({"error": str(exc)}), 409

    @app.post("/api/trash/empty")
    def trash_empty():
        payload = request.get_json(silent=True) or {}
        if payload.get("confirmed") is not True:
            return jsonify({"error": "Empty Trash requires confirmed=true"}), 400
        try: return jsonify({"results": app.trash_storage.empty_trash(True)})
        except (ClipError, OSError) as exc: return jsonify({"error": str(exc)}), 409

    @app.get("/api/jobs/<job_id>")
    def job(job_id):
        snapshot = app.job_manager.snapshot(job_id)
        if snapshot is None:
            return jsonify({"error": "Job not found"}), 404
        return jsonify({"job": public_job(snapshot)})

    @app.get("/api/projects/<project_id>/editing-state")
    def get_editing_state(project_id):
        snapshot = app.job_manager.snapshot(project_id)
        if snapshot is None: return jsonify({"error": "Project not found"}), 404
        state = snapshot.get("editing_state") or {}
        for clip in (snapshot.get("edited_clips") or snapshot.get("clips") or []):
            state = initialize_editing_state({**snapshot, "editing_state": state}, clip)
        return jsonify({"schema_version": EDITING_STATE_SCHEMA, "project_id": project_id, "state": state})

    @app.patch("/api/projects/<project_id>/editing-state")
    def patch_editing_state(project_id):
        snapshot = app.job_manager.snapshot(project_id); payload = request.get_json(silent=True) or {}
        if snapshot is None: return jsonify({"error": "Project not found"}), 404
        requested_clip_id = str(payload.get("clip_id") or "")
        clip = next((item for item in (snapshot.get("edited_clips") or snapshot.get("clips") or []) if str(item.get("clip_id") or item.get("filename")) == requested_clip_id), None)
        if not clip: return jsonify({"error": "Unknown clip identifier"}), 400
        try:
            state = initialize_editing_state({**snapshot, "editing_state": snapshot.get("editing_state") or {}}, clip)
            clip_id = str(clip.get("clip_id") or f"clip:{snapshot.get('id')}:{clip.get('filename')}")
            current = state["clip_states"][clip_id].get("revision", 0)
            if payload.get("revision") is not None and int(payload["revision"]) != current: return jsonify({"error": "Editing state revision conflict", "revision": current}), 409
            state = update_editing_clip(state, clip_id, payload.get("changes") or {}, clip.get("duration", 0)); app.job_manager._update(project_id, editing_state=state)
            return jsonify({"schema_version": EDITING_STATE_SCHEMA, "state": state})
        except (TypeError, ValueError) as exc: return jsonify({"error": str(exc)}), 400

    @app.post("/api/jobs/<job_id>/retry")
    def retry_job(job_id):
        snapshot = app.job_manager.snapshot(job_id)
        if snapshot is None:
            return jsonify({"error": "Job not found"}), 404
        if snapshot.get("status") not in {"interrupted", "failed", "cancelled"}:
            return jsonify({"error": "Only interrupted, failed, or cancelled jobs can be retried"}), 409
        try:
            source_path = Path(snapshot.get("input_path", "")).resolve()
            input_dir = app.config["INPUT_DIR"].resolve()
            if input_dir not in source_path.parents or not source_path.is_file():
                raise ClipError("Retry unavailable: the managed source video is missing")
            validate_video(source_path)
            previous = snapshot.get("source") or {}
            source = {"kind": "retry_existing", "path": str(source_path), "filename": source_path.name,
                      "max_clips": int(previous.get("max_clips", 5)), "min_duration": float(previous.get("min_duration", 3)),
                      "max_duration": float(previous.get("max_duration", 8)), "mode": previous.get("mode", "basic"),
                      "captions_enabled": bool(previous.get("captions_enabled")),
                      "framing_mode": previous.get("framing_mode", "center"), "layout_mode": previous.get("layout_mode", "solo_focus"), "retry_of": job_id}
            job = app.job_manager.submit(source)
            return jsonify({"job": public_job(job)}), 202
        except (ClipError, OSError, ValueError, TypeError) as exc:
            return jsonify({"error": str(exc)}), 409

    @app.post("/api/jobs/<job_id>/export")
    def export_edits(job_id):
        snapshot = app.job_manager.snapshot(job_id)
        if snapshot is None:
            return jsonify({"error": "Job not found"}), 404
        if snapshot.get("status") != "complete":
            return jsonify({"error": "Only completed jobs can be re-exported"}), 409
        payload = request.get_json(silent=True) or {}
        edits = payload.get("clips")
        if not isinstance(edits, list) or not edits:
            return jsonify({"error": "Provide at least one clip boundary"}), 400
        job_dir = safe_child(app.config["JOB_DIR"], job_id)
        manifest_path = safe_child(job_dir, "manifest.json")
        try:
            original = json.loads(manifest_path.read_text(encoding="utf-8"))
            source_path = Path(snapshot.get("input_path", ""))
            if not source_path.is_file():
                raise ClipError("Managed source is no longer available")
            duration = media_duration(probe_media(source_path))
            by_name = {entry["filename"]: dict(entry) for entry in original}
            edited_manifest = []
            project_root = project_media_root(app, snapshot)
            edited_root = project_root / "edited" if snapshot.get("project_output_dir") else job_dir
            for edit in edits:
                if not isinstance(edit, dict) or edit.get("filename") not in by_name:
                    raise ClipError("Unknown clip filename")
                start = float(edit.get("start"))
                end = float(edit.get("end"))
                if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start or end > duration + 0.25:
                    raise ClipError("Clip boundaries are outside the source video")
                entry = by_name[edit["filename"]]
                entry["source_filename"] = entry["filename"]
                entry["start"] = round(start, 3)
                entry["duration"] = round(min(end, duration) - start, 3)
                if snapshot.get("project_output_dir"):
                    stem = Path(entry.get("filename", "short.mp4")).stem
                    version = 2
                    while (edited_root / f"{stem}_v{version:02d}.mp4").exists():
                        version += 1
                    entry["filename"] = f"{stem}_v{version:02d}.mp4"
                if (snapshot.get("source") or {}).get("framing_mode") == "smart":
                    entry["framing"] = analyze_reframe(source_path, entry["start"], entry["duration"])
                layout_mode = validate_layout_mode(edit.get("layout_mode") or (snapshot.get("source") or {}).get("layout_mode", "solo_focus"))
                entry["layout_mode"] = layout_mode
                if layout_mode != "solo_focus":
                    entry["layout"] = analyze_layout(source_path, entry["start"], entry["duration"], layout_mode)
                else:
                    entry.pop("layout", None)
                edited_manifest.append(entry)
            edited_dir = safe_child(edited_root, f"clips-edited-{uuid.uuid4().hex}" if not snapshot.get("project_output_dir") else ".")
            edited_manifest_path = safe_child(job_dir, f"manifest-edited-{uuid.uuid4().hex}.json")
            edited_manifest_path.write_text(json.dumps(edited_manifest, indent=2) + "\n", encoding="utf-8")
            results = run_batch(source_path, edited_manifest_path, edited_dir)
            failures = [message for _, success, message in results if not success]
            if failures:
                return jsonify({"error": "; ".join(failures)}), 422
            clips = []
            for index, entry in enumerate(edited_manifest):
                clip_path = safe_child(edited_dir, entry["filename"])
                framing = entry.get("framing") or {}
                layout = entry.get("layout") or {}
                media_path = f"project/edited/{entry['filename']}" if snapshot.get("project_output_dir") else f"{edited_dir.name}/{entry['filename']}"
                clips.append({**entry, **metadata_summary(clip_path), "trash_item_id": app.trash_storage._item_id(job_id, entry["filename"]), "media_url": f"/media/{job_id}/{media_path}", "framing_mode": entry.get("framing_mode") or framing.get("mode", "full_content"), "framing_fallback": bool(framing.get("fallback", False)), "framing_reason": framing.get("reason"), "face_detected": bool(framing.get("face_detected", False)), "tracking_applied": bool(framing.get("tracking_applied", False)), "center_fallback": bool(framing.get("center_fallback", False)), "face_samples": int(framing.get("face_samples", 0)), "face_detections": int(framing.get("face_detections", 0)), "face_track_count": int(framing.get("face_track_count", 0)), "subject_switches": int(framing.get("subject_switches", 0)), "active_speaker_evidence": framing.get("active_speaker_evidence"), "layout_mode": layout.get("mode", "solo_focus"), "layout_requested": layout.get("requested_mode", "solo_focus"), "layout_fallback": bool(layout.get("fallback", False)), "layout_reason": layout.get("reason")})
            records = list(snapshot.get("export_records") or [])
            records.append({"kind": "boundary-edit", "created_at": utc_now(), "directory": edited_dir.name, "filenames": [entry["filename"] for entry in edited_manifest], "layout_modes": [entry.get("layout_mode", "solo_focus") for entry in edited_manifest]})
            app.job_manager._update(job_id, edited_clips=clips, export_records=records)
            return jsonify({"clips": clips}), 200
        except (ClipError, OSError, ValueError, TypeError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/media/<job_id>/<path:relative_path>")
    def media(job_id, relative_path):
        snapshot = app.job_manager.snapshot(job_id)
        job_dir = project_media_root(app, snapshot or {"id": job_id})
        file_path = safe_child(job_dir, relative_path.removeprefix("project/") if relative_path.startswith("project/") else relative_path)
        if not file_path.is_file() and relative_path.startswith("project/edited/"):
            legacy_edited = safe_child(job_dir, "edited/edited/" + relative_path.removeprefix("project/edited/"))
            if legacy_edited.is_file():
                file_path = legacy_edited
                relative_path = "project/edited/edited/" + relative_path.removeprefix("project/edited/")
        if snapshot and any(clip.get("trashed") and clip.get("filename") == Path(relative_path).name for clip in snapshot.get("clips", [])):
            return jsonify({"error": "Media is in Trash"}), 404
        if not file_path.is_file() or file_path.suffix.lower() not in {".mp4", ".jpg", ".jpeg", ".png", ".srt", ".ass", ".vtt", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}:
            return jsonify({"error": "Media not found"}), 404
        return send_from_directory(job_dir, relative_path.removeprefix("project/") if relative_path.startswith("project/") else relative_path, as_attachment=False)

    @app.post("/api/jobs/<job_id>/captions")
    def captions(job_id):
        snapshot = app.job_manager.snapshot(job_id)
        if snapshot is None:
            return jsonify({"error": "Job not found"}), 404
        if snapshot.get("status") != "complete":
            return jsonify({"error": "Only completed jobs can export captions"}), 409
        job_dir = safe_child(app.config["JOB_DIR"], job_id)
        media_root = project_media_root(app, snapshot)
        transcript_path = safe_child(job_dir, "transcript.json")
        payload = request.get_json(silent=True) or {}
        filename = str(payload.get("filename", ""))
        if Path(filename).name != filename or Path(filename).suffix.lower() != ".mp4":
            return jsonify({"error": "Invalid clip filename"}), 400
        clip_entries = list(snapshot.get("clips", [])) + list(snapshot.get("edited_clips", []))
        matches = [item for item in clip_entries if item.get("filename") == filename]
        media_reference = payload.get("media_url")
        entry = next((item for item in matches if media_reference and item.get("media_url") == media_reference), None) if media_reference else (matches[0] if matches else None)
        if entry is None:
            return jsonify({"error": "Unknown clip filename or media reference"}), 400
        if not transcript_path.is_file() and payload.get("captions") is None:
            reason = (snapshot.get("detection") or {}).get("reason", "transcription was unavailable")
            return jsonify({"error": f"Captions unavailable: Basic fallback used ({reason}); provide manual caption segments"}), 409
        try:
            fmt = payload.get("format", "both")
            if fmt not in {"srt", "ass", "both"}: raise ClipError("Invalid caption format")
            style = validate_style(payload.get("style"))
            transcript = json.loads(transcript_path.read_text(encoding="utf-8")) if transcript_path.is_file() else {"segments": []}
            requested = payload.get("captions")
            clip_offset = float(payload.get("clip_offset", 0))
            editor_duration = float(payload.get("editor_duration", float(entry["duration"]) - clip_offset))
            if not math.isfinite(clip_offset) or not math.isfinite(editor_duration) or clip_offset < 0 or editor_duration < 0 or clip_offset + editor_duration > float(entry["duration"]) + 0.05:
                raise ClipError("Caption editor range is outside the selected clip")
            editor_start = editor_end = None
            if payload.get("editor_start") is not None or payload.get("editor_end") is not None:
                editor_start = float(payload.get("editor_start")); editor_end = float(payload.get("editor_end"))
                if not math.isfinite(editor_start) or not math.isfinite(editor_end) or editor_end <= editor_start or not math.isclose(editor_start - float(entry["start"]), clip_offset, abs_tol=0.05) or not math.isclose(editor_end - editor_start, editor_duration, abs_tol=0.05):
                    raise ClipError("Caption source and clip-relative editor ranges do not match")
            if requested is not None:
                if not isinstance(requested, list):
                    raise ClipError("Caption segments must be a list")
                editor_items = []
                for index, caption in enumerate(requested, 1):
                    start = float(caption.get("start")); end = float(caption.get("end")); text_value = str(caption.get("text", "")).strip()
                    if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start or end > editor_duration + 0.05 or not text_value:
                        raise ClipError("Caption segment is outside the selected editor range or empty")
                    editor_items.append({"index": index, "start": round(start, 3), "end": round(end, 3), "text": text_value})
                items = [{**caption, "start": round(caption["start"] + clip_offset, 3), "end": round(caption["end"] + clip_offset, 3)} for caption in editor_items]
            else:
                full_items = transcript_captions(transcript, entry["start"], entry["start"] + entry["duration"])
                editor_items = []
                for caption in full_items:
                    start = max(float(caption["start"]), clip_offset)
                    end = min(float(caption["end"]), clip_offset + editor_duration)
                    if end > start:
                        editor_items.append({**caption, "start": round(start - clip_offset, 3), "end": round(end - clip_offset, 3), "index": len(editor_items) + 1})
                items = [{**caption, "start": round(caption["start"] + clip_offset, 3), "end": round(caption["end"] + clip_offset, 3)} for caption in editor_items]
            target = safe_child(media_root, "captions")
            target.mkdir(exist_ok=True)
            stem = Path(filename).stem + "-" + uuid.uuid4().hex[:10]
            caption_prefix = f"/media/{job_id}/project/captions" if snapshot.get("project_output_dir") else f"/media/{job_id}/captions"
            response = {"captions": editor_items, "caption_available": bool(editor_items), "caption_status": "Captions ready" if editor_items else "No transcript text in this clip", "style": style}
            vtt = target / f"{stem}.vtt"; write_vtt(items, vtt); response["vtt_url"] = f"{caption_prefix}/{vtt.name}"
            if fmt in {"srt", "both"}:
                out = target / f"{stem}.srt"; write_srt(items, out); response["srt_url"] = f"{caption_prefix}/{out.name}"
            if fmt in {"ass", "both"} or payload.get("burn"):
                out = target / f"{stem}.ass"; write_ass(items, out, style); response["ass_url"] = f"{caption_prefix}/{out.name}"
            if payload.get("burn"):
                media_url = str(entry.get("media_url", ""))
                prefix = f"/media/{job_id}/"
                if media_url.startswith(prefix):
                    relative_media = media_url[len(prefix):]
                    if relative_media.startswith("project/"): relative_media = relative_media[len("project/"):]
                    source = safe_child(media_root, relative_media)
                else:
                    source = safe_child(media_root, "shorts" if (media_root / "shorts").is_dir() else "clips") / filename
                if not source.is_file(): raise ClipError("Selected clip media is unavailable")
                out = target / f"{stem}-captioned.mp4"; burn_subtitles(source, response.get("ass_url") and target / Path(response["ass_url"]).name, out)
                response["burned_url"] = f"{caption_prefix}/{out.name}"; response["display_media_url"] = response["burned_url"]
            exports = list(snapshot.get("caption_exports") or [])
            exports.append({"created_at": utc_now(), "filename": filename, "media_url": entry.get("media_url"), "captions": items, "editor_captions": editor_items, "clip_offset": clip_offset, "editor_start": editor_start, "editor_end": editor_end, "style": style, "vtt": response.get("vtt_url"), "srt": response.get("srt_url"), "ass": response.get("ass_url"), "burned": response.get("burned_url")})
            app.job_manager._update(job_id, caption_exports=exports)
            return jsonify(response)
        except (ClipError, OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return jsonify({"error": str(exc)}), 400

    return app


def resolve_managed_video(app, identifier):
    if not identifier or not isinstance(identifier, str) or len(identifier) != 24:
        raise ClipError("Invalid existing-video identifier")
    for path in app.config["INPUT_DIR"].iterdir():
        if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS and hmac.compare_digest(video_identifier(app.config["SECRET_KEY"], path), identifier):
            if not path.exists():
                raise ClipError("Selected video no longer exists")
            validate_video(path)
            return path
    raise ClipError("Selected video was not found")


def public_job(job):
    result = dict(job)
    if result.get("id"):
        result["project_id"] = hashlib.sha256(f"project:{result['id']}".encode()).hexdigest()[:32]
    if result.get("project_trashed") or result.get("project_deleted"):
        return {"id": result.get("id"), "status": "trashed", "project_trashed": bool(result.get("project_trashed")), "project_deleted": bool(result.get("project_deleted")), "clips": [], "source": {}}
    result.pop("input_path", None)
    result.pop("project_output_dir", None)
    if not result.get("project_display_name"):
        result["project_display_name"] = project_name("", "", (result.get("source") or {}).get("filename"), result.get("id", ""))[0]
    source = dict(result.get("source") or {})
    source.pop("path", None)
    result["source"] = source
    # Trashed reels remain in persisted history, but are not active editor or
    # gallery media. The Trash API is the authoritative history for them.
    caption_exports = result.get("caption_exports") or []
    def restore_caption_state(items):
        for clip in items:
            if not isinstance(clip, dict) or not clip.get("filename"):
                continue
            clip.setdefault("clip_id", hashlib.sha256(f"clip:{job.get('id')}:{clip['filename']}".encode()).hexdigest()[:32])
            clip.setdefault("title", Path(clip["filename"]).stem)
            saved = next((item for item in reversed(caption_exports) if isinstance(item, dict) and item.get("filename") == clip["filename"] and (not item.get("media_url") or item.get("media_url") == clip.get("media_url"))), None)
            if saved:
                clip["caption_segments"] = saved.get("editor_captions", saved.get("captions", []))
                clip["caption_style"] = saved.get("style", {})
                clip["caption_available"] = bool(saved.get("captions"))
                if saved.get("editor_start") is not None and saved.get("editor_end") is not None:
                    clip["editor_trim_start"] = saved["editor_start"]
                    clip["editor_trim_end"] = saved["editor_end"]
                if saved.get("burned"):
                    clip["captioned_media_url"] = saved["burned"]
                    clip["display_media_url"] = saved["burned"]
    clips = result.get("clips")
    if isinstance(clips, list):
        result["trashed_clip_count"] = sum(1 for clip in clips if isinstance(clip, dict) and clip.get("trashed"))
        active_clips = [clip for clip in clips if not isinstance(clip, dict) or not clip.get("trashed")]
        for clip in active_clips:
            if isinstance(clip, dict) and clip.get("filename") and not clip.get("trash_item_id"):
                clip["trash_item_id"] = hashlib.sha256(f"clip:{job.get('id')}:{clip['filename']}".encode()).hexdigest()[:32]
        restore_caption_state(active_clips)
        result["clips"] = active_clips
    edited = result.get("edited_clips")
    if isinstance(edited, list):
        restore_caption_state([clip for clip in edited if isinstance(clip, dict) and not clip.get("trashed")])
    return result


app = create_app()


if __name__ == "__main__":
    print("Clipping Studio running locally at http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=int(os.environ.get("CLIPPING_STUDIO_PORT", "5000")), threaded=True)
