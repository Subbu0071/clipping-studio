import tempfile
import unittest
import time
from unittest import mock
from pathlib import Path
from app import create_app

class SubtitleStudioApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); root=Path(self.temp.name); self.job="b"*32; self.project=root/"projects"/"p"; (self.project/"shorts").mkdir(parents=True); (self.project/"shorts"/"clip.mp4").write_bytes(b"fixture")
        self.app=create_app({"TESTING":True,"JOB_DIR":root/"jobs","PROJECTS_DIR":root/"projects","METADATA_DIR":root/"meta","INPUT_DIR":root/"input"}); self.app.job_manager.jobs[self.job]={"id":self.job,"project_id":self.job,"project_display_name":"P","project_output_dir":str(self.project),"status":"complete","clips":[{"clip_id":"c","filename":"clip.mp4","duration":10}]}; self.client=self.app.test_client(); self.asset=self.client.get("/api/studios/media").get_json()["projects"][0]["assets"][0]["asset_id"]
    def tearDown(self): self.temp.cleanup()
    def url(self): return f"/api/studios/projects/{self.job}/assets/{self.asset}/subtitles"
    def test_manual_save_unicode_and_revision_conflict(self):
        initial=self.client.get(self.url()).get_json(); payload={"revision":initial["revision"],"segments":[{"start":1,"end":3,"text":"नमस्ते world"}]}
        saved=self.client.patch(self.url(),json=payload); self.assertEqual(saved.status_code,200); self.assertEqual(saved.get_json()["captions"]["segments"][0]["origin"],"manual")
        conflict=self.client.patch(self.url(),json=payload); self.assertEqual(conflict.status_code,409)
    def test_invalid_empty_and_overlapping_segments_rejected(self):
        revision=self.client.get(self.url()).get_json()["revision"]
        for segments in ([{"start":1,"end":2,"text":""}],[{"start":1,"end":3,"text":"a"},{"start":2,"end":4,"text":"b"}]):
            self.assertEqual(self.client.patch(self.url(),json={"revision":revision,"segments":segments}).status_code,400)

    def test_transcription_worker_uses_structured_project_media_root(self):
        captured=[]
        def fake_transcribe(path, work, **kwargs):
            captured.append(Path(path)); return {"schema_version":"transcript.v1","language":"en","segments":[{"id":0,"start":0,"end":1,"text":"Hello"}],"engine":"test","model":"test"}
        with mock.patch("app.transcribe_asset", side_effect=fake_transcribe):
            response=self.client.post(f"/api/studios/projects/{self.job}/assets/{self.asset}/transcription",json={"language":"en"}); self.assertEqual(response.status_code,202); job_id=response.get_json()["job"]["id"]
            for _ in range(30):
                status=self.client.get(f"/api/studios/transcription/{job_id}").get_json()
                if status.get("status") in {"completed","failed"}: break
                time.sleep(.02)
        self.assertEqual(status["status"],"completed"); self.assertEqual(captured[0],self.project/"shorts"/"clip.mp4")

if __name__ == "__main__": unittest.main()
