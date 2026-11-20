import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import detect_highlights


class HighlightIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.media = self.root / "synthetic.mp4"
        command = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=red:s=320x180:r=10:d=2",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=10:d=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(self.media),
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            self.fail(result.stderr)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_detects_schema_and_clamps_non_overlapping_candidates(self):
        manifest = detect_highlights.detect_candidates(self.media, 2, 1, 2)
        self.assertGreaterEqual(len(manifest), 1)
        self.assertLessEqual(len(manifest), 2)
        for entry in manifest:
            self.assertEqual(set(entry), {"start", "duration", "title", "filename"})
            self.assertGreaterEqual(entry["start"], 0)
            self.assertLessEqual(entry["start"] + entry["duration"], 4.25)
        for left, right in zip(manifest, manifest[1:]):
            self.assertLessEqual(left["start"] + left["duration"], right["start"])

    def test_cli_pipeline_exports_verified_vertical_clips(self):
        manifest_path = self.root / "manifest.json"
        output_dir = self.root / "clips"
        result = subprocess.run(
            ["python", "detect_highlights.py", "--input", str(self.media), "--output-manifest", str(manifest_path),
             "--max-clips", "2", "--min-duration", "1", "--max-duration", "2", "--export-dir", str(output_dir)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        entries = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(len(entries), len(list(output_dir.glob("*.mp4"))))
        for entry in entries:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0",
                 str(output_dir / entry["filename"])], capture_output=True, text=True, check=True,
            )
            self.assertIn("1080,1920", probe.stdout)


class SilentVideoTests(unittest.TestCase):
    def test_no_audio_is_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory) / "silent.mp4"
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                 "testsrc=size=320x180:rate=10:duration=3", "-c:v", "libx264", str(media)], check=True,
            )
            manifest = detect_highlights.detect_candidates(media, 1, 1, 2)
            self.assertEqual(len(manifest), 1)


if __name__ == "__main__":
    unittest.main()
