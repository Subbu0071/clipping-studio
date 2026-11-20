import unittest
from pathlib import Path

from app import create_app, APP_VERSION


class FrontendSmokeTests(unittest.TestCase):
    def test_template_and_script_share_required_initialization_elements(self):
        app = create_app({"TESTING": True})
        html = app.test_client().get("/").get_data(as_text=True)
        required = ["app-shell", "page-title", "job-form", "job-status", "gallery", "stat-projects", "setting-version", "framing-control-template", "framing-mode"]
        for element_id in required:
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn(f'data-ui-version="{APP_VERSION}"', html)
        self.assertIn(f'v={APP_VERSION}', html)
        script = (Path(__file__).resolve().parents[1] / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("verifyMarkup", script)
        self.assertIn("missing", script)
        self.assertIn("framing_mode", script)
        self.assertIn("ensureFramingControl", script)

    def test_assets_and_health_report_the_same_version(self):
        app = create_app({"TESTING": True})
        client = app.test_client()
        self.assertEqual(client.get("/api/health").get_json()["version"], APP_VERSION)
        for asset in ("/static/js/app.js", "/static/css/styles.css", "/static/css/reframe.css", "/static/app.js", "/static/styles.css", "/static/reframe.css"):
            self.assertEqual(client.get(asset, query_string={"v": APP_VERSION}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
