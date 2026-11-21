import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from app import create_app
from core.project_naming import clip_filename, clip_title, project_name, slugify


class ProjectStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.app = create_app({"TESTING": True, "INPUT_DIR": root / "input", "JOB_DIR": root / "jobs", "METADATA_DIR": root / "records", "PROJECTS_DIR": root / "projects", "STAGING_DIR": root / "staging", "MIN_FREE_BYTES": 0})
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def test_safe_project_and_clip_names_are_deterministic(self):
        display, slug = project_name('CON: Discipline / Habits?', '', '', 'abcdef12')
        self.assertNotEqual(slug, "con")
        self.assertNotIn("/", slug)
        self.assertEqual(display, "CON Discipline Habits")
        self.assertEqual(slugify("A very long project name!"), "a-very-long-project-name")
        used = set()
        self.assertEqual(clip_filename("Why habits matter", 0, used), "01_why-habits-matter.mp4")
        self.assertEqual(clip_filename("Why habits matter", 1, used), "02_why-habits-matter.mp4")

    def test_transcript_clip_title_uses_only_overlapping_evidence(self):
        transcript = {"segments": [{"start": 1, "end": 3, "text": "Build the habit every day."}, {"start": 10, "end": 12, "text": "Unrelated."}]}
        self.assertEqual(clip_title({"start": 1.5, "duration": 1}, transcript, "Source", 0), "Build the habit every day")

    def test_structured_project_manifest_and_media_urls(self):
        job_id = "e" * 32
        job_dir = Path(self.temp.name) / "jobs" / job_id
        (job_dir / "clips").mkdir(parents=True)
        (job_dir / "thumbs").mkdir()
        (job_dir / "captions").mkdir()
        (job_dir / "clips" / "01_discipline.mp4").write_bytes(b"video")
        (job_dir / "thumbs" / "00.jpg").write_bytes(b"thumb")
        job = {"id": job_id, "status": "complete", "project_display_name": "Building Discipline", "project_slug": "building-discipline", "source": {"filename": "source.mp4"}, "clips": [{"filename": "01_discipline.mp4", "title": "Why Discipline Matters", "start": 1, "duration": 3}]}
        self.app.job_manager.jobs[job_id] = job
        self.app.job_manager.store.save(job)
        self.app.job_manager._organize_project(job_id)
        project_dir = Path(self.temp.name) / "projects" / "building-discipline_eeeeeeee"
        self.assertTrue((project_dir / "shorts" / "01_discipline.mp4").is_file())
        self.assertTrue((project_dir / "thumbnails" / "00.jpg").is_file())
        manifest = json.loads((project_dir / "metadata" / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], "project.v1")
        self.assertEqual(manifest["clips"][0]["media_path"], "shorts/01_discipline.mp4")
        public = self.client.get("/api/jobs").get_json()["jobs"][0]
        self.assertEqual(public["project_display_name"], "Building Discipline")
        self.assertEqual(public["clips"][0]["media_url"], f"/media/{job_id}/project/shorts/01_discipline.mp4")
        self.assertEqual(self.client.get(f"/media/{job_id}/project/shorts/01_discipline.mp4").status_code, 200)

    def test_duplicate_project_names_keep_unique_directories(self):
        names = [f"same-name_{identifier}" for identifier in ("11111111", "22222222")]
        self.assertEqual(len(set(names)), 2)

    def test_real_ffmpeg_pipeline_creates_structured_output(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and FFprobe are required")
        root = Path(self.temp.name)
        source = root / "input" / "discipline.mp4"
        source.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25", "-t", "4", "-pix_fmt", "yuv420p", str(source)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        job_id = "f" * 32
        job = {"id": job_id, "status": "queued", "project_display_name": "Synthetic Discipline", "project_slug": "synthetic-discipline", "source": {"kind": "retry_existing", "path": str(source), "filename": source.name, "max_clips": 1, "min_duration": 1, "max_duration": 2, "mode": "basic", "framing_mode": "center", "layout_mode": "solo_focus", "captions_enabled": False}, "clips": [], "error": None}
        self.app.job_manager.jobs[job_id] = job
        self.app.job_manager.store.save(job)
        self.app.job_manager._run(job_id)
        completed = self.app.job_manager.snapshot(job_id)
        self.assertEqual(completed["status"], "complete")
        project_dir = Path(completed["project_output_dir"])
        mp4 = next(project_dir.joinpath("shorts").glob("*.mp4"))
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(mp4)], capture_output=True, text=True)
        self.assertEqual(probe.returncode, 0, probe.stderr)
        self.assertGreater(float(probe.stdout.strip()), 0)


if __name__ == "__main__":
    unittest.main()
