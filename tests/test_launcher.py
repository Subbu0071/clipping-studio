import unittest
from pathlib import Path


class LauncherRegressionTests(unittest.TestCase):
    def test_root_wrapper_delegates_to_packaged_launcher(self):
        root_launcher = Path("start_clipping_studio.ps1").read_text(encoding="utf-8")
        self.assertIn("scripts\\start_clipping_studio.ps1", root_launcher)

    def test_launcher_requires_version_and_project_identity_before_reuse(self):
        launcher = Path("scripts/start_clipping_studio.ps1").read_text(encoding="utf-8")
        self.assertIn("$expectedVersion = 'phase8.2'", launcher)
        self.assertIn("$expectedHealthContract = 'phase8.2-project-trash-1'", launcher)
        self.assertNotIn("phase7.5", launcher)
        self.assertIn("$expectedInstanceId", launcher)
        self.assertIn("Get-ReadinessFailure", launcher)
        self.assertIn("health.port missing", launcher)
        self.assertIn("version mismatch", launcher)
        self.assertIn("health contract mismatch", launcher)
        self.assertIn("instance_id mismatch", launcher)
        self.assertIn("port mismatch", launcher)
        self.assertIn("Readiness check:", launcher)
        self.assertIn("Test-CurrentProjectProcess", launcher)
        self.assertIn("/api/trash", launcher)
        self.assertIn("$($health.port)", launcher)
        self.assertIn("$belongsToCurrentProject", launcher)
        self.assertIn("-ArgumentList $appPath", launcher)
        self.assertIn(".venv\\Scripts\\python.exe", launcher)
        self.assertIn("$venvPython", launcher)
        self.assertIn("Test-Path -LiteralPath $venvPython", launcher)
        self.assertIn("it will not be stopped", launcher)


if __name__ == "__main__":
    unittest.main()
