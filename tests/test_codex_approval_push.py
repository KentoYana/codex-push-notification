from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest import mock


MODULE_PATH = Path(__file__).resolve().parents[1] / "codex_approval_push.py"
SPEC = importlib.util.spec_from_file_location("codex_approval_push", MODULE_PATH)
assert SPEC and SPEC.loader
notifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(notifier)


class NotificationFormattingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = {
            "pushover_token": "token",
            "pushover_user_key": "user",
            "pushover_device": "codex-ipad",
            "host_label": "Kentos-Mac-mini",
            "project_aliases": {"/work/Honzon": "Honzon"},
        }

    def test_formats_required_context_without_command(self) -> None:
        payload = {
            "cwd": "/work/Honzon",
            "hook_event_name": "PermissionRequest",
            "tool_name": "Bash",
            "tool_input": {
                "command": "printf a-secret",
                "description": "command requires permission",
            },
        }
        title, message = notifier.format_notification(payload, self.config)
        self.assertEqual(title, "🔐 Codex approval required")
        self.assertEqual(
            message,
            "Project: Honzon\n"
            "Host: Kentos-Mac-mini\n"
            "Tool: Bash\n"
            "Reason: command requires permission",
        )
        self.assertNotIn("a-secret", message)

    def test_falls_back_when_description_is_missing(self) -> None:
        _, message = notifier.format_notification(
            {"cwd": "/work/Project", "tool_name": "apply_patch", "tool_input": {}},
            self.config,
        )
        self.assertIn("Reason: file change requires permission", message)


class DeliveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = {
            "pushover_token": "token",
            "pushover_user_key": "user",
            "pushover_device": "codex-ipad",
            "priority": 1,
        }

    def test_validates_exact_device_before_sending(self) -> None:
        responses = [
            {"status": 1, "devices": ["codex-ipad"]},
            {"status": 1, "request": "request-id"},
        ]
        with mock.patch.object(notifier, "post_form", side_effect=responses) as post:
            request_id = notifier.send_notification(
                {"cwd": "/work/Honzon", "tool_name": "Bash", "tool_input": {}},
                self.config,
            )
        self.assertEqual(request_id, "request-id")
        self.assertEqual(post.call_args_list[0].args[0], "users/validate.json")
        self.assertEqual(post.call_args_list[1].args[0], "messages.json")
        self.assertEqual(post.call_args_list[1].args[1]["device"], "codex-ipad")

    def test_invalid_device_fails_closed_without_message_request(self) -> None:
        with mock.patch.object(
            notifier,
            "post_form",
            return_value={"status": 0, "devices": ["iphone"]},
        ) as post:
            with self.assertRaisesRegex(notifier.PushError, "refusing to send"):
                notifier.send_notification(
                    {"cwd": "/work/Honzon", "tool_name": "Bash", "tool_input": {}},
                    self.config,
                )
        self.assertEqual(post.call_count, 1)

    def test_non_permission_event_is_ignored(self) -> None:
        payload = io.StringIO(json.dumps({"hook_event_name": "Stop"}))
        with mock.patch.object(notifier, "load_config", return_value=self.config), mock.patch.object(
            notifier, "read_payload", return_value=json.loads(payload.getvalue())
        ), mock.patch.object(notifier, "send_notification") as send:
            self.assertEqual(notifier.run(["hook"]), 0)
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
