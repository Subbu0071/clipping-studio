import tempfile
import unittest
from pathlib import Path
import subprocess
import json
from unittest import mock


try:
    from app import create_app
    FLASK_AVAILABLE = True
except ModuleNotFoundError:
    FLASK_AVAILABLE = False


@unittest.skipUnless(FLASK_AVAILABLE, "Flask is not installed")
class DashboardApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.app = create_app({
            "TESTING": True,
            "INPUT_DIR": root / "input",
            "JOB_DIR": root / "jobs",
            "STAGING_DIR": root / "staging",
            "MIN_FREE_BYTES": 0,
            "MAX_CONTENT_LENGTH": 1024 * 1024,
        })
        self.client = self.app.test_client()
        self.media = root / "source.mp4"
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "testsrc=size=320x180:rate=10:duration=3", "-c:v", "libx264", str(self.media)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.managed = root / "input" / self.media.name
        self.managed.write_bytes(self.media.read_bytes())

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_health_and_index(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertIn(b"Turn long-form", self.client.get("/").data)

    def test_requires_exactly_one_source(self):
        response = self.client.post("/api/jobs", data={})
        self.assertEqual(response.status_code, 400)

    def test_rejects_unsafe_upload_type(self):
        response = self.client.post("/api/jobs", data={"file": (bytes(8), "../../unsafe.txt")}, content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)

    def test_existing_selection_uses_opaque_id_and_supports_multiple_jobs(self):
        videos = self.client.get("/api/videos").get_json()["videos"]
        self.assertEqual(len(videos), 1)
        identifier = videos[0]["id"]
        self.assertEqual(len(identifier), 24)
        self.assertNotIn(str(self.managed), identifier)
        submitted = []

        def submit(source):
            submitted.append(source)
            return {"id": str(len(submitted)), "source": source}

        with mock.patch.object(self.app.job_manager, "submit", side_effect=submit):
            first = self.client.post("/api/jobs", data={"existing_id": identifier, "mode": "smart", "framing_mode": "smart"})
            second = self.client.post("/api/jobs", data={"existing_id": identifier})
        self.assertEqual(first.status_code, 202)
        self.assertEqual(second.status_code, 202)
        self.assertEqual(len(submitted), 2)
        self.assertEqual(submitted[0]["kind"], "existing")
        self.assertEqual(submitted[0]["video_id"], submitted[1]["video_id"])
        self.assertEqual(submitted[0]["mode"], "smart")
        self.assertEqual(submitted[0]["framing_mode"], "smart")
        self.assertEqual(submitted[1]["layout_mode"], "solo_focus")

    def test_layout_mode_is_validated_and_persisted_in_submission_settings(self):
        videos = self.client.get("/api/videos").get_json()["videos"]
        with mock.patch.object(self.app.job_manager, "submit", return_value={"id": "1", "source": {}}) as submit:
            response = self.client.post("/api/jobs", data={"existing_id": videos[0]["id"], "layout_mode": "dual_stacked"})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(submit.call_args.args[0]["layout_mode"], "dual_stacked")
        bad = self.client.post("/api/jobs", data={"existing_id": videos[0]["id"], "layout_mode": "speaker"})
        self.assertEqual(bad.status_code, 400)

    def test_unknown_existing_video_is_rejected(self):
        response = self.client.post("/api/jobs", data={"existing_id": "0" * 24})
        self.assertEqual(response.status_code, 400)

    def test_failed_upload_job_cleans_staging_file(self):
        staged = self.app.config["STAGING_DIR"] / "uploads" / "staged.mp4"
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"staged")
        job_id = "cleanup-test"
        source = {"kind": "file", "path": str(staged), "max_clips": 1, "min_duration": 1, "max_duration": 2}
        self.app.job_manager.jobs[job_id] = {"id": job_id, "source": source}
        with mock.patch("app.import_local", side_effect=RuntimeError("synthetic failure")):
            with self.assertRaises(RuntimeError):
                self.app.job_manager._run(job_id)
        self.assertFalse(staged.exists())

    def test_edit_export_uses_isolated_directory_and_validates_boundaries(self):
        job_id = "edit-export-test"
        job_dir = self.app.config["JOB_DIR"] / job_id
        job_dir.mkdir()
        manifest = [{"start": 0, "duration": 1, "title": "Test", "filename": "highlight_01.mp4"}]
        (job_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.app.job_manager.jobs[job_id] = {
            "id": job_id, "status": "complete", "source": {}, "input_path": str(self.managed),
            "clips": manifest, "error": None,
        }
        response = self.client.post(f"/api/jobs/{job_id}/export", json={"clips": [{"filename": "highlight_01.mp4", "start": 0.2, "end": 1.2}]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["clips"][0]["duration"], 1.0)
        self.assertEqual(self.app.job_manager.snapshot(job_id)["edited_clips"][0]["duration"], 1.0)
        self.assertTrue(list(job_dir.glob("clips-edited-*/highlight_01.mp4")))
        invalid = self.client.post(f"/api/jobs/{job_id}/export", json={"clips": [{"filename": "highlight_01.mp4", "start": -1, "end": 1}]})
        self.assertEqual(invalid.status_code, 400)

    def test_caption_exports_and_basic_fallback_is_explicit(self):
        job_id = "caption-test"
        job_dir = self.app.config["JOB_DIR"] / job_id
        (job_dir / "clips").mkdir(parents=True)
        clip = job_dir / "clips" / "highlight_01.mp4"
        clip.write_bytes(self.managed.read_bytes())
        (job_dir / "transcript.json").write_text(json.dumps({"schema_version": "transcript.v1", "language": "en", "segments": [{"start": 0, "end": 1, "text": "Hello world."}]}), encoding="utf-8")
        entry = {"filename": "highlight_01.mp4", "start": 0, "duration": 1, "title": "Test"}
        self.app.job_manager.jobs[job_id] = {"id": job_id, "status": "complete", "source": {}, "clips": [entry], "error": None, "detection": {"mode": "smart", "fallback": False}}
        response = self.client.post(f"/api/jobs/{job_id}/captions", json={"filename": entry["filename"], "format": "both"})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["caption_available"])
        self.assertEqual(self.client.get(data["vtt_url"]).status_code, 200)
        self.assertEqual(self.client.get(data["srt_url"]).status_code, 200)
        self.assertEqual(self.client.get(data["ass_url"]).status_code, 200)
        edited_caption = self.client.post(f"/api/jobs/{job_id}/captions", json={"filename": entry["filename"], "format": "both", "captions": [{"start": 0, "end": 0.5, "text": "Edited caption"}]})
        self.assertEqual(edited_caption.status_code, 200)
        self.assertIn("Edited caption", self.client.get(edited_caption.get_json()["srt_url"]).get_data(as_text=True))
        saved = self.app.job_manager.snapshot(job_id)["caption_exports"][-1]
        self.assertEqual(saved["captions"][0]["text"], "Edited caption")
        self.assertIn("style", saved)

        basic_id = "basic-caption-test"
        (self.app.config["JOB_DIR"] / basic_id / "clips").mkdir(parents=True)
        (self.app.config["JOB_DIR"] / basic_id / "clips" / entry["filename"]).write_bytes(self.managed.read_bytes())
        self.app.job_manager.jobs[basic_id] = {"id": basic_id, "status": "complete", "source": {}, "clips": [entry], "error": None, "detection": {"mode": "basic", "fallback": True, "reason": "no audio"}}
        response = self.client.post(f"/api/jobs/{basic_id}/captions", json={"filename": entry["filename"]})
        self.assertEqual(response.status_code, 409)
        self.assertIn("Basic fallback", response.get_json()["error"])
        manual = self.client.post(f"/api/jobs/{basic_id}/captions", json={"filename": entry["filename"], "captions": [{"start": 0, "end": 0.5, "text": "Manual caption"}], "format": "both"})
        self.assertEqual(manual.status_code, 200)
        self.assertEqual(manual.get_json()["captions"][0]["text"], "Manual caption")

    def test_completed_job_recovers_after_app_restart(self):
        job_id = "d" * 32
        job_dir = self.app.config["JOB_DIR"] / job_id
        (job_dir / "clips").mkdir(parents=True)
        (job_dir / "clips" / "highlight_01.mp4").write_bytes(self.managed.read_bytes())
        manifest = [{"filename": "highlight_01.mp4", "start": 0, "duration": 1, "title": "Recovered"}]
        (job_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        job = {"id": job_id, "status": "complete", "stage": "Ready", "progress": 100, "source": {"kind": "existing", "framing_mode": "smart"}, "created_at": "now", "updated_at": "now", "clips": [{**manifest[0], "media_url": f"/media/{job_id}/clips/highlight_01.mp4", "framing_mode": "center_fallback", "framing_fallback": True}], "error": None}
        self.app.job_manager.jobs[job_id] = job
        self.app.job_manager.store.save(job)
        restarted = create_app({"TESTING": True, "INPUT_DIR": self.app.config["INPUT_DIR"], "JOB_DIR": self.app.config["JOB_DIR"], "STAGING_DIR": self.app.config["STAGING_DIR"], "METADATA_DIR": self.app.config["METADATA_DIR"], "MIN_FREE_BYTES": 0})
        recovered = restarted.job_manager.snapshot(job_id)
        self.assertEqual(recovered["status"], "complete")
        self.assertEqual(recovered["source"]["framing_mode"], "smart")
        self.assertTrue(recovered["clips"][0]["framing_fallback"])
        self.assertEqual(restarted.test_client().get(f"/media/{job_id}/clips/highlight_01.mp4").status_code, 200)

    def test_interrupted_job_is_terminal_and_retry_creates_new_job(self):
        job_id = "e" * 32
        source = {"kind": "existing", "filename": self.managed.name, "max_clips": 1, "min_duration": 1, "max_duration": 2, "mode": "basic", "captions_enabled": False, "framing_mode": "smart"}
        self.app.job_manager.jobs[job_id] = {"id": job_id, "status": "interrupted", "stage": "Interrupted by application restart", "progress": 35, "source": source, "input_path": str(self.managed), "clips": [], "error": "restart"}
        submitted = []
        with mock.patch.object(self.app.job_manager, "submit", side_effect=lambda payload: submitted.append(payload) or {"id": "f" * 32, "source": payload}):
            response = self.client.post(f"/api/jobs/{job_id}/retry")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(submitted[0]["kind"], "retry_existing")
        self.assertEqual(submitted[0]["retry_of"], job_id)
        self.assertEqual(submitted[0]["framing_mode"], "smart")

    def test_restart_marks_running_job_interrupted(self):
        job_id = "1" * 32
        job = {"id": job_id, "status": "running", "stage": "Transcribing", "progress": 35, "source": {}, "clips": [], "error": None, "updated_at": "now"}
        self.app.job_manager.store.save(job)
        restarted = create_app({"TESTING": True, "INPUT_DIR": self.app.config["INPUT_DIR"], "JOB_DIR": self.app.config["JOB_DIR"], "STAGING_DIR": self.app.config["STAGING_DIR"], "METADATA_DIR": self.app.config["METADATA_DIR"], "MIN_FREE_BYTES": 0})
        recovered = restarted.job_manager.snapshot(job_id)
        self.assertEqual(recovered["status"], "interrupted")
        self.assertIn("stopped", recovered["error"].lower())


if __name__ == "__main__":
    unittest.main()
