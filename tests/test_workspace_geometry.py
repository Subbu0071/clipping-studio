"""Execute the production geometry functions in Node without browser dependencies."""
import pathlib
import shutil
import subprocess
import unittest


class WorkspaceGeometryTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is unavailable')
    def test_production_geometry(self):
        source = pathlib.Path('web/static/js/app.js').read_text(encoding='utf-8')
        functions = source[source.index('  function fitSubtitleRectangle('):source.index('  function configureSubtitleWorkspace(')]
        checks = r'''
const assert = require('node:assert/strict');
for (const [iw,ih] of [[1080,1920],[1920,1080],[1080,1080]]) {
  for (const [w,h] of [[800,450],[320,600],[1,1],[500,240]]) {
    const r = fitSubtitleRectangle(w,h,iw,ih);
    assert(r.width <= w + 1e-8 && r.height <= h + 1e-8);
    assert(Math.abs(r.width/r.height-iw/ih)<1e-8);
    assert(Math.abs(r.left*2+r.width-w)<1e-8);
    assert(Math.abs(r.top*2+r.height-h)<1e-8);
  }
}
for (const bad of [0,-1,NaN,Infinity]) assert.equal(fitSubtitleRectangle(500,400,bad,1080),null);
assert.equal(subtitleTimeAt(150,100,1000,100),5);
assert(Math.abs(subtitleTimeAt(150,-400,1000,100)-55)<1e-8);
assert(Math.abs(subtitleTimeAt(150,-400,2000,100)-27.5)<1e-8);
assert.equal(subtitleTimeAt(-100,0,1000,100),0);
assert.equal(subtitleTimeAt(2000,0,1000,100),100);
assert.equal(subtitleTimeAt(10,0,0,100),0);
'''
        result = subprocess.run(['node', '-e', functions + checks], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
