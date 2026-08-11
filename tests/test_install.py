from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest


MODULE_PATH = Path(__file__).resolve().parents[1] / "install.py"
SPEC = importlib.util.spec_from_file_location("installer", MODULE_PATH)
assert SPEC and SPEC.loader
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class InstallMergeTests(unittest.TestCase):
    def test_preserves_existing_hooks_and_is_idempotent(self) -> None:
        data = {
            "hooks": {
                "Stop": [
                    {"hooks": [{"type": "command", "command": "/existing"}]}
                ]
            }
        }
        executable = Path("/Users/example/.local/bin/codex-approval-push")
        self.assertTrue(installer.merge_hook(data, executable))
        self.assertFalse(installer.merge_hook(data, executable))
        self.assertIn("Stop", data["hooks"])
        groups = data["hooks"]["PermissionRequest"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["matcher"], ".*")
        self.assertEqual(groups[0]["hooks"][0]["timeout"], 12)

    def test_launch_agent_runs_desktop_watcher(self) -> None:
        plist = installer.launch_agent_plist(
            Path("/Users/example/.local/bin/codex-approval-push"),
            Path("/Users/example/Library/Logs/watcher.log"),
        )
        self.assertIn("com.openai.codex-approval-push-watcher", plist)
        self.assertIn("codex-approval-push", plist)
        self.assertIn("<string>watch</string>", plist)


if __name__ == "__main__":
    unittest.main()
