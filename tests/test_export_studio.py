import json, shutil, subprocess, tempfile, unittest
from pathlib import Path
from services.export_render import render_combined

class ExportStudioTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"): self.skipTest("FFmpeg and FFprobe are required")
        self.root=Path(tempfile.mkdtemp(prefix="export-studio-test-")); self.source=self.root/"source.mp4"; self.output=self.root/"final.mp4"
        subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y","-f","lavfi","-i","testsrc=size=320x180:rate=25:duration=3","-f","lavfi","-i","sine=frequency=440:duration=3","-c:v","libx264","-c:a","aac","-shortest",str(self.source)],check=True)
    def tearDown(self): shutil.rmtree(self.root,ignore_errors=True)
    def test_combined_pipeline_applies_trim_visual_and_subtitles(self):
        state={"trim":{"start":1,"end":2},"visual":{"preset":"vibrant","brightness":.1,"contrast":1.1,"saturation":1.2,"watermark":{"enabled":True,"text":"V1"}},"captions":{"segments":[{"start":1.2,"end":1.8,"text":"Synthetic caption"}],"style":{}},"layout":{},"audio":{}}
        _,manifest=render_combined(self.source,self.output,state,3,320,180,[],{"trim":True,"layout":False,"visual":True,"subtitles":True,"audio":False})
        data=json.loads(subprocess.run(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(self.output)],capture_output=True,text=True,check=True).stdout)
        self.assertAlmostEqual(float(data["format"]["duration"]),1,delta=.2); self.assertEqual(manifest["trim"]["start"],1); self.assertEqual(manifest["trim"]["end"],2)

if __name__=="__main__": unittest.main()
