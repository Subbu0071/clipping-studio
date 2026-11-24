import unittest

from storage.editing_state import validate_audio_state
from services.audio_render import validate_audio_settings


class AudioFoundationTests(unittest.TestCase):
    def test_multitrack_state_normalizes_ids_and_preserves_shape(self):
        state = validate_audio_state({"tracks": [{"name": "Music", "segments": [{"audio_asset_id": "a1", "timeline_start": 1, "timeline_end": 3, "source_trim_start": 0, "source_trim_end": 2}]}], "master_volume": 1}, 10)
        self.assertEqual(len(state["tracks"]), 1)
        self.assertTrue(state["tracks"][0]["track_id"])
        self.assertTrue(state["tracks"][0]["segments"][0]["segment_id"])
        self.assertEqual(state["tracks"][0]["segments"][0]["timeline_start"], 1.0)

    def test_invalid_track_limit_and_segment_bounds_are_rejected(self):
        with self.assertRaises(ValueError):
            validate_audio_state({"tracks": [{"segments": []} for _ in range(5)]}, 10)
        with self.assertRaises(ValueError):
            validate_audio_state({"tracks": [{"segments": [{"timeline_start": 8, "timeline_end": 11, "source_trim_start": 0, "source_trim_end": 3}]}]}, 10)

    def test_legacy_single_input_audio_settings_validate(self):
        self.assertEqual(validate_audio_settings({"volume": 0.5, "fade_in": 1}, 10)["volume"], 0.5)
        with self.assertRaises(Exception):
            validate_audio_settings({"volume": 3}, 10)


if __name__ == "__main__":
    unittest.main()
