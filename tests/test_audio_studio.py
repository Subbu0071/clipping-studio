import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from services.audio_render import render_multitrack
from storage.editing_state import validate_audio_state


class AudioStudioProductionTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and FFprobe are required")
        self.root = Path(tempfile.mkdtemp(prefix="audio-studio-test-"))
        self.video = self.root / "source.mp4"
        self.music = self.root / "music.wav"
        self.output = self.root / "rendered.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=3", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(self.video)], check=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=1", "-c:a", "pcm_s16le", str(self.music)], check=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_state_invariants_and_multitrack_render(self):
        state = validate_audio_state({"tracks": [{"category": "original", "name": "Original Audio", "locked": True, "segments": []}, {"category": "music", "name": "Background Music", "segments": [{"audio_asset_id": "music", "timeline_start": 1, "timeline_end": 2, "source_trim_start": 0, "source_trim_end": 1, "gain": 1, "fade_in": .1, "fade_out": .1}]}]}, 3)
        render_multitrack(self.video, self.output, state, 3, [{"audio_asset_id": "music", "path": str(self.music)}])
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(self.output)], capture_output=True, text=True, check=True)
        data = json.loads(probe.stdout); streams = data["streams"]
        self.assertTrue(any(s.get("codec_type") == "video" for s in streams))
        self.assertTrue(any(s.get("codec_type") == "audio" for s in streams))
        self.assertAlmostEqual(float(data["format"]["duration"]), 3, delta=.15)

    def test_invalid_overlap_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_audio_state({"tracks": [{"category": "music", "segments": [{"audio_asset_id": "x", "timeline_start": 0, "timeline_end": 2, "source_trim_start": 0, "source_trim_end": 2}, {"audio_asset_id": "x", "timeline_start": 1, "timeline_end": 2, "source_trim_start": 0, "source_trim_end": 1}]}]}, 3)


if __name__ == "__main__":
    unittest.main()
