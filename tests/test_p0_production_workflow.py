import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from app import create_app


class P0ProductionWorkflowTests(unittest.TestCase):
    def test_subtitle_save_is_non_destructive_and_render_registers_new_mp4(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "projects" / "p"
            (project / "shorts").mkdir(parents=True)
            source = project / "shorts" / "generated.mp4"
            result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(source)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            app = create_app({"TESTING": True, "JOB_DIR": root / "jobs", "PROJECTS_DIR": root / "projects", "METADATA_DIR": root / "meta", "INPUT_DIR": root / "input"})
            job_id = "p" * 32
            app.job_manager.jobs[job_id] = {"id": job_id, "project_id": job_id, "project_display_name": "P0", "project_output_dir": str(project), "status": "complete", "clips": [{"clip_id": "clip-1", "filename": source.name, "media_url": f"/media/{job_id}/project/shorts/{source.name}", "duration": 2, "start": 0, "width": 640, "height": 360}]}
            client = app.test_client()
            asset = client.get("/api/studios/media").get_json()["projects"][0]["assets"][0]
            subtitles = f"/api/studios/projects/{job_id}/assets/{asset['asset_id']}/subtitles"
            initial = client.get(subtitles).get_json()
            before_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            before_count = len(list(project.rglob("*.mp4")))
            saved = client.patch(subtitles, json={"revision": initial["revision"], "segments": [{"start": .25, "end": 1.25, "text": "P0 marker"}], "style": {"font_name": "Arial", "font_size": 48, "bold": True, "primary_color": "#FFFF00"}})
            self.assertEqual(saved.status_code, 200, saved.get_json())
            self.assertEqual(before_hash, hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(before_count, len(list(project.rglob("*.mp4"))))
            restored = client.get(subtitles).get_json()["captions"]
            self.assertEqual(restored["style"]["font_size"], 48)
            rendered = client.post(f"/api/jobs/{job_id}/captions", json={"filename": source.name, "media_url": asset["media_url"], "captions": [{"start": .25, "end": 1.25, "text": "P0 marker"}], "style": {"font_name": "Arial", "font_size": 48, "bold": True, "primary_color": "#FFFF00"}, "format": "both", "burn": True})
            self.assertEqual(rendered.status_code, 200, rendered.get_json())
            burned_url = rendered.get_json()["burned_url"]
            burned = project / "captions" / Path(burned_url).name
            self.assertTrue(burned.is_file())
            self.assertEqual(client.get(burned_url).status_code, 200)
            self.assertEqual(before_hash, hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertGreater(len(list(project.rglob("*.mp4"))), before_count)


if __name__ == "__main__":
    unittest.main()
