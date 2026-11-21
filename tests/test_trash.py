import tempfile
import unittest
import hashlib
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

    def test_project_trash_restore_and_permanent_delete_isolated(self):
        source = Path(self.temp.name) / "input" / "source.mp4"
        source.parent.mkdir(parents=True, exist_ok=True); source.write_bytes(b"protected source")
        project_id = "b" * 32
        project_dir = Path(self.temp.name) / "jobs" / project_id / "clips"
        project_dir.mkdir(parents=True)
        for name in ("highlight_01.mp4", "highlight_02.mp4"):
            (project_dir / name).write_bytes(name.encode())
        self.app.job_manager.jobs[project_id] = {"id": project_id, "status": "complete", "source": {"filename": "source.mp4"}, "clips": [{"filename": "highlight_01.mp4"}, {"filename": "highlight_02.mp4"}]}
        moved = self.client.post("/api/trash/projects/move", json={"project_id": self.app.trash_storage.project_inventory()[1]["id"]})
        self.assertEqual(moved.status_code, 200)
        trash_id = moved.get_json()["item"]["trash_id"]
        self.assertNotIn(project_id, [job["id"] for job in self.client.get("/api/jobs").get_json()["jobs"]])
        self.assertTrue(source.is_file())
        self.assertEqual(self.client.post("/api/trash/projects/restore", json={"trash_id": trash_id}).status_code, 200)
        self.assertTrue((Path(self.temp.name) / "jobs" / project_id / "clips" / "highlight_01.mp4").is_file())
        moved_again = self.client.post("/api/trash/projects/move", json={"project_id": hashlib.sha256(f"project:{project_id}".encode()).hexdigest()[:32]})
        self.assertEqual(moved_again.status_code, 200)
        trash_id = moved_again.get_json()["item"]["trash_id"]
        self.assertEqual(self.client.post("/api/trash/projects/permanent-delete", json={"trash_id": trash_id, "confirmed": True}).status_code, 200)
        self.assertFalse((Path(self.temp.name) / "jobs" / project_id).exists())
        self.assertTrue(source.is_file())

    def test_zero_clip_failed_project_is_deletable_and_restorable(self):
        project_id = "c" * 32
        job = {"id": project_id, "status": "failed", "source": {"filename": "failed-source.mp4"}, "clips": [], "error": "synthetic failure"}
        self.app.job_manager.jobs[project_id] = job
        self.app.job_manager.store.save(job)
        public = self.client.get("/api/jobs").get_json()["jobs"]
        item = next(entry for entry in public if entry["id"] == project_id)
        self.assertTrue(item["project_deletion"]["allowed"])
        project_key = hashlib.sha256(f"project:{project_id}".encode()).hexdigest()[:32]
        moved = self.client.post("/api/trash/projects/move", json={"project_id": project_key})
        self.assertEqual(moved.status_code, 200)
        trash_id = moved.get_json()["item"]["trash_id"]
        self.assertNotIn(project_id, [entry["id"] for entry in self.client.get("/api/jobs").get_json()["jobs"]])
        self.assertEqual(self.client.post("/api/trash/projects/restore", json={"trash_id": trash_id}).status_code, 200)
        self.assertIn(project_id, [entry["id"] for entry in self.client.get("/api/jobs").get_json()["jobs"]])
        moved_again = self.client.post("/api/trash/projects/move", json={"project_id": project_key}).get_json()["item"]
        self.assertEqual(self.client.post("/api/trash/projects/permanent-delete", json={"trash_id": moved_again["trash_id"], "confirmed": True}).status_code, 200)
        self.assertTrue((Path(self.temp.name) / "projects" / project_id / "job.json").is_file())
        self.assertNotIn(project_id, [entry["id"] for entry in self.client.get("/api/jobs").get_json()["jobs"]])

    def test_active_project_deletion_is_disabled_with_reason(self):
        project_id = "d" * 32
        job = {"id": project_id, "status": "running", "source": {}, "clips": []}
        self.app.job_manager.jobs[project_id] = job
        self.app.job_manager.store.save(job)
        item = next(entry for entry in self.client.get("/api/jobs").get_json()["jobs"] if entry["id"] == project_id)
        self.assertFalse(item["project_deletion"]["allowed"])
        self.assertIn("processing", item["project_deletion"]["reason"])

    def test_bulk_permanent_delete_removes_multiple_clips(self):
        sibling = Path(self.temp.name) / "jobs" / self.job_id / "clips" / "highlight_02.mp4"
        sibling.write_bytes(b"sibling")
        self.app.job_manager.jobs[self.job_id]["clips"].append({"filename": sibling.name})
        items = self.app.trash_storage.inventory()
        for item in items:
            moved = self.client.post("/api/trash/move", json={"item_id": item["id"]})
            self.assertEqual(moved.status_code, 200)
        trashed = self.client.get("/api/trash").get_json()["items"]
        result = self.client.post("/api/trash/bulk-permanent-delete", json={"trash_ids": [item["trash_id"] for item in trashed], "confirmed": True})
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.get_json()["ok"])
        self.assertEqual(self.client.get("/api/trash").get_json()["items"], [])

    def test_bulk_delete_rejects_project_clip_overlap_before_deleting(self):
        project_id = "e" * 32
        root = Path(self.temp.name) / "jobs" / project_id
        (root / "clips").mkdir(parents=True)
        (root / "clips" / "highlight_01.mp4").write_bytes(b"project")
        self.app.job_manager.jobs[project_id] = {"id": project_id, "status": "complete", "source": {}, "clips": [{"filename": "highlight_01.mp4"}]}
        clip_item = self.app.trash_storage.inventory()[-1]
        moved_clip = self.client.post("/api/trash/move", json={"item_id": clip_item["id"]}).get_json()["results"][0]["item"]
        project_item = {"trash_id": "f" * 32, "type": "project", "job_id": project_id, "state": "trashed", "path": str(root), "trash_path": str(Path(self.temp.name) / "trash" / "payload"), "size": 0}
        self.app.trash_storage._write_json(self.app.trash_storage.root / project_item["trash_id"] / "record.json", project_item)
        result = self.client.post("/api/trash/bulk-permanent-delete", json={"trash_ids": [moved_clip["trash_id"], project_item["trash_id"]], "confirmed": True})
        self.assertEqual(result.status_code, 409)
        self.assertIn("either a project", result.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
