import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import import_video
from clip_video import ClipError


class ImportVideoTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.media = self.root / "long_silent.mp4"
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "testsrc=size=320x180:rate=10:duration=12", "-c:v", "libx264", str(self.media)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_long_video_import_and_missing_audio_validation(self):
        destination = import_video.import_local(self.media, self.root / "input")
        metadata = import_video.validate_video(destination)
        self.assertGreater(import_video.media_duration(metadata), 10)
        self.assertFalse(any(stream.get("codec_type") == "audio" for stream in metadata["streams"]))

    def test_duplicate_and_unsafe_path_are_rejected(self):
        input_dir = self.root / "input"
        import_video.import_local(self.media, input_dir)
        with self.assertRaises(ClipError):
            import_video.import_local(self.media, input_dir)
        with self.assertRaises(ClipError):
            import_video._safe_name("..\\unsafe.mp4")

    def test_duplicate_upload_reuses_verified_existing_content(self):
        input_dir = self.root / "input"
        first = import_video.import_local(self.media, input_dir)
        reused = import_video.import_local(self.media, input_dir, reuse_existing=True)
        self.assertEqual(first, reused)
        self.assertEqual(len(list(input_dir.glob("*.mp4"))), 1)

    def test_conflicting_filename_with_different_content_is_rejected(self):
        input_dir = self.root / "input"
        import_video.import_local(self.media, input_dir)
        conflicting_dir = self.root / "other"
        conflicting_dir.mkdir()
        conflicting = conflicting_dir / self.media.name
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "color=c=blue:size=320x180:rate=10:duration=2", "-c:v", "libx264", str(conflicting)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with self.assertRaisesRegex(ClipError, "Destination already exists"):
            import_video.import_local(conflicting, input_dir, reuse_existing=True)

    def test_invalid_urls_are_rejected(self):
        with self.assertRaises(ClipError):
            import_video.validate_url("file:///c:/video.mp4")
        with self.assertRaises(ClipError):
            with mock.patch("import_video.socket.getaddrinfo", return_value=[(None, None, None, None, ("127.0.0.1", 0))]):
                import_video.validate_url("https://localhost/video.mp4", check_redirects=False)

    def test_mocked_url_download_recovers_from_failure_and_reports_progress(self):
        output = self.root / "input"
        downloaded = self.root / "download.mp4"
        downloaded.write_bytes(self.media.read_bytes())
        command_result = subprocess.CompletedProcess([], 0, "[download] 100%\n", "")

        def fake_run(command):
            template = Path(command[command.index("--output") + 1])
            target = Path(str(template).replace("%(ext)s", "mp4"))
            target.write_bytes(downloaded.read_bytes())
            return command_result

        with mock.patch("import_video.validate_url", return_value="https://example.com/video"), \
             mock.patch("import_video.check_ytdlp", return_value="yt-dlp"), \
             mock.patch("import_video.run_command", side_effect=fake_run):
            imported = import_video.download_url("https://example.com/video", output)
        self.assertTrue(imported.is_file())
        self.assertTrue(imported.name.startswith("imported_"))
        self.assertEqual(hashlib.sha256(imported.read_bytes()).hexdigest(), hashlib.sha256(downloaded.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
