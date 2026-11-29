import unittest
from pathlib import Path

from app import APP_INSTANCE_ID, APP_VERSION, HEALTH_CONTRACT, create_app


class FrontendSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = (Path(__file__).resolve().parents[1] / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")

    def test_template_and_script_share_required_initialization_elements(self):
        app = create_app({"TESTING": True})
        html = app.test_client().get("/").get_data(as_text=True)
        required = ["app-shell", "page-title", "job-form", "job-status", "gallery", "stat-projects", "setting-version", "framing-control-template", "framing-mode", "layout-control-template", "layout-mode"]
        for element_id in required:
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn(f'data-ui-version="{APP_VERSION}"', html)
        self.assertIn(f'v={APP_VERSION}', html)
        self.assertIn("/static/css/styles.css", html)
        self.assertIn("/static/css/reframe.css", html)
        self.assertIn("/static/js/app.js", html)
        script = self.script
        self.assertIn("verifyMarkup", script)
        self.assertIn("missing", script)
        self.assertIn("framing_mode", script)
        self.assertIn("active-speaker evidence unavailable", script)
        self.assertIn("ensureFramingControl", script)
        self.assertIn("ensureLayoutControl", script)
        self.assertIn("layout_mode", script)
        self.assertIn('gallery.classList.add("hidden")', script)
        self.assertIn('projectSelect.innerHTML', script)
        self.assertIn('editor-play-toggle', script)
        self.assertIn('editor-caption-overlay', script)
        self.assertIn('gallery").style.display = "none"', script)
        self.assertIn('projectSelect.innerHTML=projects.map', script)
        self.assertIn('editor-project-card', script)
        self.assertIn('1 project available', script)
        self.assertIn('grid-template-areas:"toolbar toolbar toolbar" "clips preview inspector" "timeline timeline timeline"', (Path(__file__).resolve().parents[1] / "web" / "static" / "css" / "reframe.css").read_text(encoding="utf-8"))
        self.assertIn('inspector-section', script)
        self.assertIn('editor-timeline::before', (Path(__file__).resolve().parents[1] / "web" / "static" / "css" / "reframe.css").read_text(encoding="utf-8"))
        self.assertIn('editor-replay', script)
        self.assertIn('editor-time-display', script)
        self.assertIn('#view-editor > .section-heading { display:none; }', (Path(__file__).resolve().parents[1] / "web" / "static" / "css" / "reframe.css").read_text(encoding="utf-8"))
        self.assertIn('export-edits")?.classList.add("hidden")', script)
        self.assertIn('editor-clip-list', script)
        self.assertIn('class="editor-preview-frame"', script)
        self.assertIn('editor-media-rail', script)
        self.assertIn('filename:clip.source_filename || clip.filename, start, end, layout_mode', script)
        self.assertIn('clip.caption_segments', script)
        self.assertIn('editor-start-handle").min', script)
        self.assertIn('editor-project-select', script)
        self.assertIn('selectedProjectId', script)
        self.assertIn('selectedClipId', script)
        self.assertIn('selectEditorClip(button.dataset.editorClip)', script)
        self.assertIn('editor-media-rail', (Path(__file__).resolve().parents[1] / "web" / "static" / "css" / "reframe.css").read_text(encoding="utf-8"))
        self.assertIn('video.currentTime>=end', script)
        self.assertIn('Caption times must be inside the selected clip-relative trim range.', script)
        self.assertIn("Move to Trash", script)
        self.assertIn("Clip moved to Trash", script)
        self.assertIn("/api/trash/move", script)
        self.assertIn("/api/trash/bulk-permanent-delete", script)
        self.assertIn("confirm-modal", script)
        self.assertIn("select-all-trash", script)
        self.assertIn("trash-empty", script)

    def test_startup_defaults_to_dashboard_and_restores_completed_job_silently(self):
        self.assertIn('ensureFramingControl(); ensureLayoutControl(); ensureTrashView(); showView("dashboard"); loadWorkspace();', self.script)
        self.assertNotIn('if (location.hash) showView', self.script)
        self.assertIn('if (preferred) await openJob(preferred.id, false);', self.script)
        self.assertIn('function completeJob(job, navigate = true)', self.script)
        self.assertIn('if (navigate) showView("editor")', self.script)

    def test_explicit_project_open_and_sidebar_navigation_still_select_views(self):
        self.assertIn('async function openJob(id, navigate = true)', self.script)
        self.assertIn('completeJob(job, navigate)', self.script)
        self.assertIn('button.dataset.section === name', self.script)
        self.assertIn('button.classList.toggle("active", button.dataset.section === name)', self.script)
        self.assertIn('showView(button.dataset.section)', self.script)

    def test_assets_and_health_report_the_same_version(self):
        app = create_app({"TESTING": True})
        client = app.test_client()
        health = client.get("/api/health").get_json()
        self.assertEqual(health["version"], APP_VERSION)
        self.assertEqual(health["instance_id"], APP_INSTANCE_ID)
        self.assertEqual(health["health_contract"], HEALTH_CONTRACT)
        self.assertIn("port", health)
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
