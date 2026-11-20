import tempfile
import unittest
from pathlib import Path

import batch_clips
from clip_video import ClipError


class BatchManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.input_path = self.root / "sample.mp4"
        self.input_path.touch()

    def tearDown(self):
        self.temp_dir.cleanup()

    def assertInvalid(self, manifest):
        with self.assertRaises(ClipError):
            batch_clips.validate_manifest(manifest, self.input_path, 10.0)

    def test_invalid_input_is_rejected(self):
        with self.assertRaises(ClipError):
            batch_clips.run_batch(self.root / "missing.mp4", self.root / "manifest.json", self.root / "out")

    def test_out_of_range_timestamp_is_rejected(self):
        self.assertInvalid([{"start": 8, "duration": 3, "filename": "clip.mp4"}])

    def test_filename_conflict_is_rejected(self):
        self.assertInvalid(
            [
                {"start": 0, "duration": 2, "filename": "clip.mp4"},
                {"start": 2, "duration": 2, "filename": "CLIP.MP4"},
            ]
        )

    def test_unsafe_filename_is_rejected(self):
        self.assertInvalid([{"start": 0, "duration": 2, "filename": "..\\clip.mp4"}])

    def test_invalid_framing_metadata_is_rejected(self):
        self.assertInvalid([{"start": 0, "duration": 2, "filename": "clip.mp4", "framing": "smart"}])

    def test_invalid_layout_metadata_is_rejected(self):
        self.assertInvalid([{"start": 0, "duration": 2, "filename": "clip.mp4", "layout": "dual_stacked"}])

    def test_output_directory_cannot_target_the_source(self):
        with self.assertRaises(ClipError):
            manifest = [{"start": 0, "duration": 2, "filename": "sample.mp4"}]
            batch_clips.validate_manifest(manifest, self.input_path, 10.0, self.root)


if __name__ == "__main__":
    unittest.main()
