import pathlib
import shutil
import subprocess
import unittest


class MediaInventoryLifecycleTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is unavailable")
    def test_production_inventory_response_commits_and_renders(self):
        source = pathlib.Path("web/static/js/app.js").read_text(encoding="utf-8")
        start = source.index("  async function loadStudioInventory()")
        end = source.index("\n\n  function rememberJob", start)
        production_function = source[start:end].strip()
        harness = r'''
const assert = require("node:assert/strict");
const state = {mediaInventory: [], mediaInventoryLoading: false, mediaInventoryLoaded: false, mediaInventoryError: null, inventoryRequest: 0, selectedAssetId: null};
const diagnostics=[]; let rendered=0;
function renderSubtitleInventory(){ rendered++; }
function renderStudioShell(){ rendered++; }
function text(){}
function diag(key,value){ diagnostics.push([key,value]); }
const location={hash:"#subtitle-studio"};
let calls=0;
async function api(){ calls++; return {projects:[{project_id:"p1",assets:[{asset_id:"a1"},{asset_id:"a2"}]}]}; }
'''
        script = harness + production_function + r'''
(async()=>{
  await loadStudioInventory();
  assert.equal(state.mediaInventoryLoading,false);
  assert.equal(state.mediaInventoryLoaded,true);
  assert.equal(state.mediaInventory[0].assets.length,2);
  assert.match(diagnostics.at(-1)[1],/2 assets/);
  assert.ok(rendered>0);
  assert.equal(calls,1);
})().catch(error=>{console.error(error);process.exit(1)});
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
