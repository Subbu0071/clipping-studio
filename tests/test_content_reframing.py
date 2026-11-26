import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.batch_clips import run_batch
from core.clip_video import content_fit_filter
from core.smart_reframe import crop_geometry


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is unavailable")
class ContentReframingTests(unittest.TestCase):
    def test_fit_geometry_preserves_source_aspect_ratio(self):
        self.assertEqual(crop_geometry(1920, 1080), (606, 1080))
        self.assertIn("force_original_aspect_ratio=decrease", content_fit_filter())
        self.assertIn("pad=1080:1920", content_fit_filter())

    def test_full_content_and_blur_modes_produce_vertical_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24", "-t", "1", "-pix_fmt", "yuv420p", str(source)], check=True)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps([
                {"start": 0, "duration": 1, "filename": "fit.mp4", "framing_mode": "full_content"},
                {"start": 0, "duration": 1, "filename": "blur.mp4", "framing_mode": "blur_background"},
            ]), encoding="utf-8")
            results = run_batch(source, manifest, root / "out")
            self.assertTrue(all(success for _, success, _ in results))
            for filename in ("fit.mp4", "blur.mp4"):
                probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "json", str(root / "out" / filename)], capture_output=True, text=True, check=True)
                self.assertIn('"width": 1080', probe.stdout)
                self.assertIn('"height": 1920', probe.stdout)


if __name__ == "__main__":
    unittest.main()
