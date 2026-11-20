import json
import tempfile
import unittest
from pathlib import Path

from subtitles import transcript_captions, write_ass, write_srt, write_vtt, validate_style
from clip_video import ClipError


class SubtitleTests(unittest.TestCase):
    def setUp(self):
        self.transcript = {"schema_version": "transcript.v1", "language": "hi", "segments": [
            {"start": 1.0, "end": 2.5, "text": "नमस्ते, this is a test."},
            {"start": 3.0, "end": 4.0, "text": "Second sentence."},
        ]}

    def test_clip_relative_timing_and_unicode(self):
        captions = transcript_captions(self.transcript, 1.5, 3.5)
        self.assertEqual(captions[0]["start"], 0)
        self.assertEqual(captions[0]["end"], 1.0)
        self.assertEqual(captions[1]["start"], 1.5)
        self.assertIn("नमस्ते", captions[0]["text"])

    def test_srt_and_ass_are_timestamped(self):
        with tempfile.TemporaryDirectory() as temp:
            captions = transcript_captions(self.transcript)
            srt, ass = Path(temp) / "a.srt", Path(temp) / "a.ass"
            write_srt(captions, srt); write_ass(captions, ass)
            self.assertIn("00:00:01,000 --> 00:00:02,500", srt.read_text(encoding="utf-8"))
            self.assertIn("Dialogue: 0,0:00:01.00,0:00:02.50", ass.read_text(encoding="utf-8-sig"))

    def test_webvtt_is_browser_compatible_and_unicode(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "a.vtt"
            write_vtt(transcript_captions(self.transcript), path)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("WEBVTT\n"))
            self.assertIn("0:00:01.00 --> 0:00:02.50", text)
            self.assertIn("नमस्ते", text)

    def test_style_rejects_injection(self):
        with self.assertRaises(ClipError):
            validate_style({"font_name": "Arial,\nScript: danger"})


if __name__ == "__main__":
    unittest.main()
