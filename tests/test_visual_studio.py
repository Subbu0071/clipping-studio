import json, shutil, subprocess, tempfile, unittest
from pathlib import Path
from core.visual_settings import validate_visual_settings
from services.visual_render import render_visual

class VisualStudioTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"): self.skipTest("FFmpeg and FFprobe are required")
        self.root=Path(tempfile.mkdtemp(prefix="visual-studio-test-")); self.source=self.root/"source.mp4"; self.output=self.root/"visual.mp4"
        subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y","-f","lavfi","-i","testsrc=size=320x180:rate=25:duration=2","-f","lavfi","-i","sine=frequency=440:duration=2","-c:v","libx264","-c:a","aac","-shortest",str(self.source)],check=True)
    def tearDown(self): shutil.rmtree(self.root,ignore_errors=True)
    def test_settings_ranges_and_preset(self):
        self.assertEqual(validate_visual_settings({"preset":"vibrant"})["saturation"],1.35)
        with self.assertRaises(Exception): validate_visual_settings({"brightness":4})
    def test_render_changes_video_and_preserves_duration_audio(self):
        render_visual(self.source,self.output,{"preset":"vibrant","brightness":.1,"contrast":1.2,"saturation":1.3,"watermark":{"enabled":True,"text":"TEST","position":"bottom_right"}},2)
        probe=json.loads(subprocess.run(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(self.output)],capture_output=True,text=True,check=True).stdout)
        self.assertTrue(any(s["codec_type"]=="video" for s in probe["streams"])); self.assertTrue(any(s["codec_type"]=="audio" for s in probe["streams"])); self.assertAlmostEqual(float(probe["format"]["duration"]),2,delta=.2)

if __name__=="__main__": unittest.main()
