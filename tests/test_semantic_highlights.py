import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import semantic_highlights
from clip_video import ClipError


def transcript_fixture():
    return {
        "schema_version": "transcript.v1",
        "language": "en",
        "segments": [
            {"start": 0.4, "end": 2.2, "text": "Why does this workflow matter?"},
            {"start": 2.2, "end": 4.2, "text": "It keeps the important work visible."},
            {"start": 4.5, "end": 6.0, "text": "The next step is simple."},
        ],
    }


class SemanticFixtureTests(unittest.TestCase):
    def test_schema_and_timing_alignment(self):
        candidates = semantic_highlights.build_semantic_candidates(transcript_fixture(), 8, 3, 2, 4)
        self.assertGreaterEqual(len(candidates), 1)
        first = candidates[0]
        self.assertEqual(set(first), {"start", "duration", "end", "score", "score_breakdown", "reasons", "transcript_snippet", "title", "filename"})
        self.assertGreaterEqual(first["start"], 0)
        self.assertLessEqual(first["end"], 8)
        self.assertIn("Why does this workflow matter?", first["transcript_snippet"])

    def test_overlaps_are_removed_and_boundaries_are_honored(self):
        transcript = {"schema_version": "transcript.v1", "language": "en", "segments": [
            {"start": 0, "end": 1, "text": "First useful point."},
            {"start": 1, "end": 2, "text": "Second useful point."},
            {"start": 3, "end": 4, "text": "Third useful point."},
        ]}
        candidates = semantic_highlights.build_semantic_candidates(transcript, 10, 5, 1, 4)
        for left, right in zip(candidates, candidates[1:]):
            self.assertLessEqual(left["end"], right["start"])
        self.assertTrue(all(0 <= item["start"] <= item["end"] <= 10 for item in candidates))

    def test_empty_and_unsupported_transcripts(self):
        empty = {"schema_version": "transcript.v1", "language": "en", "segments": []}
        self.assertEqual(semantic_highlights.build_semantic_candidates(empty, 5, 2, 1, 3), [])
        unsupported = {"schema_version": "transcript.v1", "language": "xx", "segments": []}
        with self.assertRaises(semantic_highlights.TranscriptionUnavailable):
            semantic_highlights.validate_transcript(unsupported)

    def test_whisper_cpp_json_is_normalized_to_versioned_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "whisper.json"
            path.write_text(json.dumps({"language": "en", "transcription": [{"offsets": {"from": 500, "to": 1800}, "text": "Hello there."}]}), encoding="utf-8")
            normalized = semantic_highlights.load_transcript(path, 3)
        self.assertEqual(normalized["schema_version"], "transcript.v1")
        self.assertEqual(normalized["segments"][0]["start"], 0.5)


class SemanticMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.media = self.root / "timed_audio.mp4"
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "testsrc=size=320x180:rate=10:duration=6", "-f", "lavfi", "-i", "sine=frequency=600:duration=6",
             "-c:v", "libx264", "-c:a", "aac", "-shortest", str(self.media)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_mocked_transcript_path_drives_smart_mode(self):
        path = self.root / "transcript.json"
        path.write_text(json.dumps(transcript_fixture()), encoding="utf-8")
        candidates, info = semantic_highlights.detect_smart_or_fallback(self.media, 2, 1, 3, self.root, path)
        self.assertEqual(info["mode"], "smart")
        self.assertFalse(info["fallback"])
        self.assertTrue(candidates)

    def test_transcription_failure_uses_basic_fallback(self):
        with mock.patch("semantic_highlights.transcribe_video", side_effect=semantic_highlights.TranscriptionUnavailable("mock failure")):
            candidates, info = semantic_highlights.detect_smart_or_fallback(self.media, 1, 1, 2, self.root)
        self.assertEqual(info["mode"], "basic")
        self.assertTrue(info["fallback"])
        self.assertTrue(candidates)

    def test_silent_media_is_graceful(self):
        silent = self.root / "silent.mp4"
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "testsrc=size=320x180:rate=10:duration=3", "-c:v", "libx264", str(silent)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with mock.patch("semantic_highlights.transcribe_video", side_effect=semantic_highlights.TranscriptionUnavailable("Video has no audio stream")):
            candidates, info = semantic_highlights.detect_smart_or_fallback(silent, 1, 1, 2, self.root)
        self.assertEqual(info["mode"], "basic")
        self.assertTrue(candidates)


if __name__ == "__main__":
    unittest.main()
