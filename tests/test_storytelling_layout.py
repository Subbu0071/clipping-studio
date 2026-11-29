import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.clip_video import create_clip, probe_media, verify_output
from services.storytelling_layout import validate_storytelling_settings


class StorytellingLayoutTests(unittest.TestCase):
    def test_geometry_preserves_complete_ultrawide_frame(self):
        settings = validate_storytelling_settings({"title": {"text": "Title"}, "hook": {"text": "Hook"}}, 1920, 800)
        self.assertEqual((settings["video"]["width"], settings["video"]["height"]), (1000, 420))
        self.assertEqual(settings["video"]["x"], 40)
        self.assertLess(settings["video"]["y"], settings["video"]["y"] + settings["video"]["height"])

    def test_render_is_exact_vertical_with_audio_and_editable_text(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source, output = root / "source.mp4", root / "story.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=1920x800:rate=30", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
            settings = validate_storytelling_settings({"title": {"text": "Unicode café"}, "hook": {"text": "Keep the whole scene"}, "branding": {"enabled": True, "text": "Channel"}}, 1920, 800)
            create_clip(SimpleNamespace(input=source, start=0, duration=2, output=output, framing_mode="storytelling", storytelling=settings, framing_plan=None, layout_plan=None))
            self.assertIsNone(verify_output(output, 2))
            metadata = probe_media(output)
            video = next(stream for stream in metadata["streams"] if stream.get("codec_type") == "video")
            self.assertEqual((video["width"], video["height"]), (1080, 1920))
            self.assertTrue(any(stream.get("codec_type") == "audio" for stream in metadata["streams"]))

    def test_invalid_storytelling_text_and_preset_are_rejected(self):
        with self.assertRaises(Exception):
            validate_storytelling_settings({"preset": "unknown"}, 1920, 1080)
        with self.assertRaises(Exception):
            validate_storytelling_settings({"hook": {"text": "x" * 241}}, 1920, 1080)


if __name__ == "__main__":
    unittest.main()
