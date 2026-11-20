import unittest
from pathlib import Path

from app import APP_INSTANCE_ID, APP_VERSION, create_app


class FrontendSmokeTests(unittest.TestCase):
    def test_template_and_script_share_required_initialization_elements(self):
        app = create_app({"TESTING": True})
        html = app.test_client().get("/").get_data(as_text=True)
        required = ["app-shell", "page-title", "job-form", "job-status", "gallery", "stat-projects", "setting-version", "framing-control-template", "framing-mode"]
        for element_id in required:
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn(f'data-ui-version="{APP_VERSION}"', html)
        self.assertIn(f'v={APP_VERSION}', html)
        self.assertIn("/static/css/styles.css", html)
        self.assertIn("/static/css/reframe.css", html)
        self.assertIn("/static/js/app.js", html)
        script = (Path(__file__).resolve().parents[1] / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("verifyMarkup", script)
        self.assertIn("missing", script)
        self.assertIn("framing_mode", script)
        self.assertIn("active-speaker evidence unavailable", script)
        self.assertIn("ensureFramingControl", script)

    def test_assets_and_health_report_the_same_version(self):
        app = create_app({"TESTING": True})
        client = app.test_client()
        health = client.get("/api/health").get_json()
        self.assertEqual(health["version"], APP_VERSION)
        self.assertEqual(health["instance_id"], APP_INSTANCE_ID)
        expectations = {
            "/static/js/app.js": ("javascript", "verifyMarkup"),
            "/static/css/styles.css": ("text/css", "--bg"),
            "/static/css/reframe.css": ("text/css", "framing-status"),
            "/static/app.js": ("javascript", "verifyMarkup"),
            "/static/styles.css": ("text/css", "--bg"),
            "/static/reframe.css": ("text/css", "framing-status"),
        }
        for asset, (mime, marker) in expectations.items():
            response = client.get(asset, query_string={"v": APP_VERSION})
            self.assertEqual(response.status_code, 200)
            self.assertIn(mime, response.content_type)
            self.assertIn(marker, response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
