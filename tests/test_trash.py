import tempfile
import unittest
from pathlib import Path

from app import create_app


class TrashStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.app = create_app({"TESTING": True, "INPUT_DIR": root / "input", "JOB_DIR": root / "jobs", "METADATA_DIR": root / "projects", "STAGING_DIR": root / "staging", "MIN_FREE_BYTES": 0})
        self.client = self.app.test_client()
        self.job_id = "a" * 32
        path = root / "jobs" / self.job_id / "clips" / "highlight_01.mp4"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"clip")
        self.app.job_manager.jobs[self.job_id] = {"id": self.job_id, "status": "complete", "clips": [{"filename": "highlight_01.mp4", "media_url": "/media/a/clips/highlight_01.mp4"}], "source": {}}

    def tearDown(self):
        self.temp.cleanup()

    def test_move_restore_and_permanent_delete_require_confirmation(self):
        item = self.app.trash_storage.inventory()[0]
        moved = self.client.post("/api/trash/move", json={"item_id": item["id"]})
        self.assertEqual(moved.status_code, 200)
        trash_id = moved.get_json()["results"][0]["item"]["trash_id"]
        self.assertEqual(self.client.get(f"/media/{self.job_id}/clips/highlight_01.mp4").status_code, 404)
        self.assertEqual(self.client.post("/api/trash/permanent-delete", json={"trash_id": trash_id}).status_code, 400)
        self.assertEqual(self.client.post("/api/trash/restore", json={"trash_id": trash_id}).status_code, 200)
        moved_again = self.client.post("/api/trash/move", json={"item_id": item["id"]}).get_json()
        trash_id = moved_again["results"][0]["item"]["trash_id"]
        result = self.client.post("/api/trash/permanent-delete", json={"trash_id": trash_id, "confirmed": True})
        self.assertEqual(result.status_code, 200)
        self.assertFalse((Path(self.temp.name) / "jobs" / self.job_id / "clips" / "highlight_01.mp4").exists())

    def test_unknown_and_active_job_are_protected(self):
        self.assertEqual(self.client.post("/api/trash/move", json={"item_id": "0" * 32}).status_code, 207)
        self.app.job_manager.jobs[self.job_id]["status"] = "running"
        item = self.app.trash_storage.inventory()
        self.assertEqual(item, [])

    def test_summary_and_empty_trash_confirmation(self):
        self.assertIn("source_video_storage", self.client.get("/api/storage/summary").get_json())
        self.assertEqual(self.client.post("/api/trash/empty", json={}).status_code, 400)

    def test_trashed_clip_is_hidden_from_job_and_editor_lists_but_sibling_remains(self):
        sibling = Path(self.temp.name) / "jobs" / self.job_id / "clips" / "highlight_02.mp4"
        sibling.write_bytes(b"sibling")
        self.app.job_manager.jobs[self.job_id]["clips"].append({"filename": sibling.name, "media_url": "/media/a/clips/highlight_02.mp4"})
        item = next(item for item in self.app.trash_storage.inventory() if item["filename"] == "highlight_01.mp4")
        response = self.client.post("/api/trash/move", json={"item_id": item["id"]})
        self.assertEqual(response.status_code, 200)
        job = self.client.get(f"/api/jobs/{self.job_id}").get_json()["job"]
        self.assertEqual([clip["filename"] for clip in job["clips"]], ["highlight_02.mp4"])
        self.assertEqual(job["trashed_clip_count"], 1)
        trash_id = response.get_json()["results"][0]["item"]["trash_id"]
        self.assertEqual(self.client.post("/api/trash/permanent-delete", json={"trash_id": trash_id, "confirmed": True}).status_code, 200)
        job_after_delete = self.client.get(f"/api/jobs/{self.job_id}").get_json()["job"]
        self.assertEqual([clip["filename"] for clip in job_after_delete["clips"]], ["highlight_02.mp4"])

    def test_deleted_clip_stays_hidden_after_app_restart(self):
        item = self.app.trash_storage.inventory()[0]
        moved = self.client.post("/api/trash/move", json={"item_id": item["id"]}).get_json()["results"][0]["item"]
        self.assertEqual(self.client.post("/api/trash/permanent-delete", json={"trash_id": moved["trash_id"], "confirmed": True}).status_code, 200)
        restarted = create_app({"TESTING": True, "INPUT_DIR": Path(self.temp.name) / "input", "JOB_DIR": Path(self.temp.name) / "jobs", "METADATA_DIR": Path(self.temp.name) / "projects", "STAGING_DIR": Path(self.temp.name) / "staging", "MIN_FREE_BYTES": 0})
        job = restarted.test_client().get(f"/api/jobs/{self.job_id}").get_json()["job"]
        self.assertEqual(job["clips"], [])
        self.assertEqual(job["trashed_clip_count"], 1)

    def test_legacy_active_clip_gets_clip_trash_identifier_in_public_job(self):
        job = self.client.get(f"/api/jobs/{self.job_id}").get_json()["job"]
        self.assertEqual(job["clips"][0]["trash_item_id"], self.app.trash_storage._item_id(self.job_id, "highlight_01.mp4"))


if __name__ == "__main__":
    unittest.main()
