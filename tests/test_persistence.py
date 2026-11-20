import json
import tempfile
import unittest
from pathlib import Path

from job_storage import JobStore, SCHEMA_VERSION


class JobStorageTests(unittest.TestCase):
    def test_atomic_round_trip_and_corrupt_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as temp:
            store = JobStore(temp)
            job = {"id": "a" * 32, "status": "complete", "clips": [], "updated_at": "now"}
            store.save(job)
            self.assertEqual(store.load_all()[0]["id"], job["id"])
            corrupt = Path(temp) / ("b" * 32) / "job.json"
            corrupt.parent.mkdir(); corrupt.write_text("{broken", encoding="utf-8")
            self.assertEqual(len(store.load_all()), 1)
            saved = json.loads((Path(temp) / ("a" * 32) / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["schema_version"], SCHEMA_VERSION)

    def test_concurrent_updates_leave_valid_json(self):
        import threading
        with tempfile.TemporaryDirectory() as temp:
            store = JobStore(temp); job = {"id": "c" * 32, "status": "running"}
            def write(index):
                copy = dict(job, progress=index)
                store.save(copy)
            threads = [threading.Thread(target=write, args=(index,)) for index in range(10)]
            for thread in threads: thread.start()
            for thread in threads: thread.join()
            self.assertEqual(len(store.load_all()), 1)
            self.assertIn("progress", store.load_all()[0])


if __name__ == "__main__":
    unittest.main()
