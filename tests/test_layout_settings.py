import unittest
from core.clip_video import ClipError
from core.layout_settings import fitted_rect, validate_layout_settings

class LayoutSettingsTests(unittest.TestCase):
    def test_presets_and_fit_geometry(self):
        self.assertEqual(validate_layout_settings({"aspect_ratio":"9:16"})["output_width"], 1080)
        rect=fitted_rect(1920,1080,400,400)
        self.assertEqual((round(rect["width"]),round(rect["height"])),(400,225))
        self.assertEqual(round(rect["top"]),88)
    def test_rejects_invalid_layout(self):
        with self.assertRaises(ClipError): validate_layout_settings({"aspect_ratio":"2:3"})
        with self.assertRaises(ClipError): validate_layout_settings({"aspect_ratio":"1:1","scale":9})

if __name__ == "__main__": unittest.main()
