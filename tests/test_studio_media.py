import tempfile
import unittest
from pathlib import Path

from app import create_app


class StudioMediaApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); root = Path(self.temp.name)
        self.job_id = "a" * 32; self.project = root / "projects" / "demo"; (self.project / "shorts").mkdir(parents=True)
        (self.project / "shorts" / "clip.mp4").write_bytes(b"fixture")
        self.app = create_app({"TESTING": True, "JOB_DIR": root / "jobs", "PROJECTS_DIR": root / "projects", "METADATA_DIR": root / "meta", "INPUT_DIR": root / "input"})
        self.app.job_manager.jobs[self.job_id] = {"id": self.job_id, "project_id": self.job_id, "project_display_name": "Demo project", "project_output_dir": str(self.project), "status": "complete", "clips": [{"clip_id": "clip-1", "filename": "clip.mp4", "title": "First clip", "duration": 2.5, "thumbnail_url": "/media/a/thumbs/01.jpg"}]}
        self.client = self.app.test_client()

    def tearDown(self): self.temp.cleanup()

    def test_inventory_and_detail_use_stable_asset_ids(self):
        response = self.client.get("/api/studios/media"); self.assertEqual(response.status_code, 200)
        data = response.get_json(); self.assertEqual(data["asset_count"], 1); asset = data["projects"][0]["assets"][0]
        self.assertEqual(asset["project_id"], self.job_id); self.assertEqual(asset["clip_id"], "clip-1"); self.assertEqual(asset["display_name"], "First clip"); self.assertEqual(asset["thumbnail_url"], "/media/a/thumbs/01.jpg")
        detail = self.client.get(f"/api/studios/projects/{self.job_id}/assets/{asset['asset_id']}"); self.assertEqual(detail.status_code, 200); self.assertEqual(detail.get_json()["asset"]["asset_id"], asset["asset_id"])

    def test_unknown_asset_and_trashed_project_are_excluded(self):
        self.assertEqual(self.client.get(f"/api/studios/projects/{self.job_id}/assets/unknown").status_code, 404)
        self.app.job_manager.jobs[self.job_id]["project_trashed"] = True
        self.assertEqual(self.client.get("/api/studios/media").get_json()["asset_count"], 0)


if __name__ == "__main__": unittest.main()
