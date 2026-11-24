import unittest
from pathlib import Path


class FrontendInitializationTests(unittest.TestCase):
    def setUp(self):
        root=Path(__file__).resolve().parents[1]
        self.script=(root/"web/static/js/app.js").read_text(encoding="utf-8")
        self.template=(root/"web/templates/index.html").read_text(encoding="utf-8")

    def test_global_init_does_not_bind_generator_controls_unconditionally(self):
        self.assertIn('const jobForm = $("#job-form"); if (jobForm)', self.script)
        self.assertIn('const fileInput = $("#file-input"); if (fileInput)', self.script)
        self.assertIn('const refresh = $("#refresh-button"); if (refresh)', self.script)

    def test_modular_navigation_and_cache_key_are_present(self):
        for section in ("subtitle-studio", "trim-studio", "layout-studio", "audio-studio", "visual-studio", "export-studio"):
            self.assertIn(f'data-section="{section}"', self.template)
        self.assertIn("frontend_build", self.template)

    def test_legacy_dynamic_workspace_is_guarded_by_creation(self):
        self.assertIn('if ($("#editor-workspace")) return;', self.script)
        self.assertIn('if (!gallery) return;', self.script)
        self.assertIn('id="editor-start-handle"', self.script)
        self.assertIn('id="editor-end-handle"', self.script)


if __name__ == "__main__": unittest.main()
