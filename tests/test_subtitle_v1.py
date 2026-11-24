import unittest

from services.subtitles import parse_caption_text
from storage.editing_state import project_segments_to_trim, validate_segments, initialize


class SubtitleV1Tests(unittest.TestCase):
    def test_srt_import_preserves_unicode_and_multiline_text(self):
        cues = parse_caption_text("1\n00:00:01,000 --> 00:00:03,500\nनमस्ते\nsecond line\n", 10, "srt")
        self.assertEqual(cues[0]["text"], "नमस्ते\nsecond line")
        self.assertEqual((cues[0]["start"], cues[0]["end"]), (1.0, 3.5))
        self.assertEqual(cues[0]["origin"], "imported")

    def test_vtt_import_and_invalid_overlap(self):
        cues = parse_caption_text("WEBVTT\n\n00:00:00.500 --> 00:00:01.000\nHello\n", 2, "vtt")
        self.assertEqual(cues[0]["start"], .5)
        with self.assertRaises(ValueError):
            validate_segments([{"start": 0, "end": 2, "text": "a"}, {"start": 1, "end": 3, "text": "b"}], 4)

    def test_trim_projection_is_non_destructive_and_clamps(self):
        source = validate_segments([
            {"id": "a", "start": 2, "end": 7, "text": "one"},
            {"id": "b", "start": 9, "end": 12, "text": "two"},
        ], 20)
        projected = project_segments_to_trim(source, 5, 10)
        self.assertEqual([(x["id"], x["start"], x["end"]) for x in projected], [("a", 0, 2), ("b", 4, 5)])
        self.assertEqual(source[0]["start"], 2)

    def test_trim_initialization_is_asset_relative_for_offset_clip(self):
        state = initialize({"id": "p1", "project_id": "p1"}, {"clip_id": "c1", "filename": "clip.mp4", "start": 30.84, "duration": 13.125})
        self.assertEqual(state["clip_states"]["c1"]["trim"], {"start": 0, "end": 13.125})
        self.assertEqual(state["clip_states"]["c1"]["original_source_relative"], {"start": 30.84, "end": 43.965})


if __name__ == "__main__":
    unittest.main()
