import json
import shutil
import subprocess
import unittest
from pathlib import Path


class AudioFrontendRuntimeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is unavailable")
    def test_timeline_helpers_cover_fit_zoom_and_coordinate_mapping(self):
        source = Path("web/static/js/app.js").read_text(encoding="utf-8")
        helper = source[:source.index("(() => {")]
        script = "const window=globalThis;" + helper + r'''
const assert = require("node:assert/strict");
assert.equal(AudioStudioTimeline.fitZoom(10, 600), 1);
assert.equal(AudioStudioTimeline.fitZoom(100, 600), .25);
assert.equal(AudioStudioTimeline.clamp(12, 0, 10), 10);
assert.equal(AudioStudioTimeline.timeAtPointer(150, 100, 100, 0, 10), 5);
assert.equal(AudioStudioTimeline.timeAtPointer(50, 100, 100, 0, 10), 0);
assert.equal(AudioStudioTimeline.timeAtPointer(250, 100, 100, 0, 10), 10);
const style=AudioStudioTimeline.segmentStyle(2,5,10);
assert.equal(style.left,20); assert.equal(style.width,30);
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
