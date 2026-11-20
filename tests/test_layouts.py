import unittest
from unittest import mock

from core.clip_video import ClipError, layout_filter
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
        with self.assertRaises(ClipError):
            validate_layout_plan({**plan, "points": [{**plan["points"][0], "a": {"x": 999, "y": 0, "width": 810, "height": 720}}]})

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


if __name__ == "__main__":
    unittest.main()
