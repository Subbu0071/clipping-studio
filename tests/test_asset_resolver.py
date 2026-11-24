import tempfile
import unittest
from pathlib import Path

from storage.asset_resolver import AmbiguousAsset, UnsafeAssetReference, build_inventory, resolve_asset


class AssetResolverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.jobs = self.root / "web_jobs"
        self.projects = self.root / "projects"
        self.jobs.mkdir(); self.projects.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_structured_original_and_edited_historical_paths(self):
        project = self.projects / "folder"; (project / "shorts").mkdir(parents=True); (project / "edited" / "edited").mkdir(parents=True)
        (project / "shorts" / "same.mp4").write_bytes(b"x")
        (project / "edited" / "edited" / "same.mp4").write_bytes(b"x")
        record = {"id": "job1", "project_id": "project1", "project_output_dir": str(project), "clips": [{"clip_id": "c1", "filename": "same.mp4", "title": "Renamed", "duration": 2}], "edited_clips": [{"clip_id": "c2", "filename": "same.mp4", "source_filename": "same.mp4", "asset_kind": "edited_version", "duration": 1}]}
        assets = build_inventory([record], projects_root=self.projects, job_root=self.jobs)
        self.assertEqual({a.asset_kind for a in assets}, {"original_generated", "edited_version"})
        self.assertEqual(len({a.asset_id for a in assets}), 2)
        self.assertEqual(next(a for a in assets if a.clip_id == "c2").media_relative_path, "edited/edited/same.mp4")
        self.assertEqual(next(a for a in assets if a.clip_id == "c1").display_name, "Renamed")

    def test_legacy_duplicate_filename_requires_disambiguation(self):
        for job in ("a" * 32, "b" * 32):
            (self.jobs / job / "clips").mkdir(parents=True)
            (self.jobs / job / "clips" / "same.mp4").write_bytes(b"x")
        records = [{"id": "a" * 32, "clips": [{"filename": "same.mp4", "duration": 2}]}, {"id": "b" * 32, "clips": [{"filename": "same.mp4", "duration": 2}]}]
        assets = build_inventory(records, job_root=self.jobs)
        with self.assertRaises(AmbiguousAsset): resolve_asset(assets, filename="same.mp4")
        self.assertEqual(resolve_asset(assets, asset_id=assets[0].asset_id), assets[0])

    def test_path_traversal_and_windows_paths_are_rejected(self):
        with self.assertRaises(UnsafeAssetReference): build_inventory([{"id": "a" * 32, "clips": [{"filename": "..\\secret.mp4"}]}], job_root=self.jobs)
        with self.assertRaises(UnsafeAssetReference): resolve_asset([], media_relative_path="C:\\secret.mp4")
        with self.assertRaises(UnsafeAssetReference): resolve_asset([], media_relative_path="\\\\server\\share\\x.mp4")

    def test_missing_media_is_not_in_active_inventory(self):
        record = {"id": "a" * 32, "clips": [{"filename": "missing.mp4"}]}
        self.assertEqual(build_inventory([record], job_root=self.jobs), [])

    def test_unknown_source_lineage_stays_unknown(self):
        job = "a" * 32; (self.jobs / job / "clips").mkdir(parents=True); (self.jobs / job / "clips" / "x.mp4").write_bytes(b"x")
        asset = build_inventory([{ "id": job, "clips": [{"filename": "x.mp4", "duration": 3}]}], job_root=self.jobs)[0]
        self.assertEqual(asset.lineage_id, asset.clip_id)
        self.assertIsNone(asset.source_asset_id)

    def test_display_name_does_not_change_identity(self):
        job = "a" * 32; (self.jobs / job / "clips").mkdir(parents=True); (self.jobs / job / "clips" / "x.mp4").write_bytes(b"x")
        first = build_inventory([{ "id": job, "clips": [{"filename": "x.mp4", "title": "One"}]}], job_root=self.jobs)[0]
        second = build_inventory([{ "id": job, "clips": [{"filename": "x.mp4", "title": "Two"}]}], job_root=self.jobs)[0]
        self.assertEqual(first.asset_id, second.asset_id)

    def test_zero_one_multiple_projects_and_trash(self):
        self.assertEqual(build_inventory([], job_root=self.jobs), [])
        job = "a" * 32; (self.jobs / job / "clips").mkdir(parents=True); (self.jobs / job / "clips" / "x.mp4").write_bytes(b"x")
        record = {"id": job, "project_id": "p", "clips": [{"filename": "x.mp4"}]}
        self.assertEqual(len(build_inventory([record], job_root=self.jobs)), 1)
        self.assertEqual(build_inventory([record], job_root=self.jobs, trashed_project_ids={"p"}), [])


if __name__ == "__main__": unittest.main()
