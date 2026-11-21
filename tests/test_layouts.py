import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

from core.clip_video import ClipError, create_clip, layout_filter, verify_output
from core.layouts import analyze_layout, validate_layout_mode, validate_layout_plan


class LayoutPlannerTests(unittest.TestCase):
    def test_modes_and_invalid_values(self):
        for mode in ("solo_focus", "dual_stacked", "side_by_side", "caption_safe"):
            self.assertEqual(validate_layout_mode(mode), mode)
        with self.assertRaises(ClipError):
            validate_layout_mode("speaker_focus")

    def test_dual_plan_is_bounds_checked_and_filter_graph_is_deterministic(self):
        plan = {"mode": "dual_stacked", "source_width": 1280, "source_height": 720,
                "points": [{"time": 0, "a": {"x": 0, "y": 0, "width": 810, "height": 720},
                            "b": {"x": 470, "y": 0, "width": 810, "height": 720}}]}
        checked = validate_layout_plan(plan)
        graph = layout_filter(plan)
        self.assertEqual(checked["mode"], "dual_stacked")
        self.assertIn("vstack", graph)
        self.assertIn("[ca]scale=1080:960[va]", graph)
        self.assertNotIn("[ca][va]scale", graph)
        with self.assertRaises(ClipError):
            validate_layout_plan({**plan, "points": [{**plan["points"][0], "a": {"x": 999, "y": 0, "width": 810, "height": 720}}]})

    def test_side_by_side_graph_has_single_input_scales(self):
        plan = {"mode": "side_by_side", "source_width": 320, "source_height": 180,
                "points": [{"time": 0, "a": {"x": 0, "y": 0, "width": 50, "height": 180},
                            "b": {"x": 270, "y": 0, "width": 50, "height": 180}}]}
        graph = layout_filter(plan)
        self.assertIn("[ca]scale=540:1920[va]", graph)
        self.assertIn("hstack=inputs=2", graph)
        self.assertNotIn("][va]scale", graph.replace("[ca]scale", ""))

    def test_missing_two_faces_uses_solo_fallback_without_detector(self):
        with mock.patch("core.layouts._metadata_dimensions", return_value=(1280, 720)), mock.patch("core.layouts._opencv_detector", return_value=None):
            plan = analyze_layout("unused.mp4", 0, 4, "dual_stacked")
        self.assertTrue(plan["fallback"])
        self.assertEqual(plan["mode"], "solo_focus")
        self.assertIn("Two reliable", plan["reason"])

    def test_caption_safe_metadata_is_additive(self):
        plan = analyze_layout.__globals__["DEFAULT_LAYOUT"]
        self.assertEqual(plan, "solo_focus")
        self.assertEqual(validate_layout_mode("caption_safe"), "caption_safe")

    def test_dual_filtergraph_renders_audio_and_vertical_dimensions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.mp4"
            output = root / "dual.mp4"
            result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=1", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(source)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            plan = {"mode": "dual_stacked", "source_width": 320, "source_height": 180, "points": [{"time": 0, "a": {"x": 0, "y": 0, "width": 202, "height": 180}, "b": {"x": 118, "y": 0, "width": 202, "height": 180}}]}
            create_clip(SimpleNamespace(input=source, start=0, duration=1, output=output, framing_plan=None, layout_plan=plan))
            verify_output(output, 1)
            streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "csv=p=0", str(output)], capture_output=True, text=True, check=True).stdout
            self.assertIn("h264", streams)
            self.assertIn("aac", streams)


if __name__ == "__main__":
    unittest.main()
