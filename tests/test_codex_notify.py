from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


MODULE_PATH = Path(__file__).resolve().parents[1] / "codex_notify.py"
SPEC = importlib.util.spec_from_file_location("codex_notify", MODULE_PATH)
assert SPEC and SPEC.loader
notifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(notifier)


class HookTests(unittest.TestCase):
    def test_permission_request_plays_approval_sound_without_output(self) -> None:
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash"}
        with mock.patch.object(notifier, "read_payload", return_value=payload), mock.patch.object(
            notifier, "play_event", return_value=Path("/approval.aiff")
        ) as play, mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(notifier.run(["hook"]), 0)
        play.assert_called_once()
        self.assertEqual(stdout.getvalue(), "")

    def test_stop_plays_completion_sound_and_returns_json(self) -> None:
        payload = {"hook_event_name": "Stop", "last_assistant_message": "Done"}
        with mock.patch.object(notifier, "read_payload", return_value=payload), mock.patch.object(
            notifier, "play_event", return_value=Path("/completion.aiff")
        ) as play, mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(notifier.run(["hook"]), 0)
        play.assert_called_once()
        self.assertEqual(stdout.getvalue(), "{}\n")

    def test_unsupported_event_is_ignored(self) -> None:
        with mock.patch.object(
            notifier, "read_payload", return_value={"hook_event_name": "SessionStart"}
        ), mock.patch.object(notifier, "play_event") as play:
            self.assertEqual(notifier.run(["hook"]), 0)
        play.assert_not_called()

    def test_sound_names_resolve_to_system_directory(self) -> None:
        config = {"approval_sound": "Ping", "completion_sound": "Glass"}
        self.assertEqual(
            notifier.sound_for({"hook_event_name": "PermissionRequest"}, config),
            Path("/System/Library/Sounds/Ping.aiff"),
        )
        self.assertEqual(
            notifier.sound_for({"hook_event_name": "Stop"}, config),
            Path("/System/Library/Sounds/Glass.aiff"),
        )


class PlaybackTests(unittest.TestCase):
    def test_default_patterns_are_distinct(self) -> None:
        self.assertEqual(
            notifier.playback_settings({"hook_event_name": "PermissionRequest"}, {}),
            (1, 1.0),
        )
        self.assertEqual(
            notifier.playback_settings({"hook_event_name": "Stop"}, {}),
            (1, 1.0),
        )

    def test_repeats_and_volume_are_bounded(self) -> None:
        with self.assertRaisesRegex(notifier.NotifyError, "between 1 and 5"):
            notifier.playback_settings(
                {"hook_event_name": "PermissionRequest"},
                {"approval_repeats": 6},
            )
        with self.assertRaisesRegex(notifier.NotifyError, "between 0.0 and 1.0"):
            notifier.playback_settings(
                {"hook_event_name": "Stop"},
                {"completion_volume": 1.1},
            )

    def test_event_launches_detached_sequence(self) -> None:
        payload = {"hook_event_name": "PermissionRequest"}
        config = {
            "approval_sound": "Funk",
            "approval_repeats": 3,
            "approval_volume": 0.9,
        }
        with mock.patch.object(notifier.subprocess, "Popen") as popen:
            sound = notifier.play_event(payload, config)
        self.assertEqual(sound, Path("/System/Library/Sounds/Funk.aiff"))
        command = popen.call_args.args[0]
        self.assertEqual(command[-4:], ["_play", str(sound), "3", "0.9"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_sequence_plays_requested_count_with_gap(self) -> None:
        completed = mock.Mock(returncode=0)
        with mock.patch.object(
            notifier.subprocess, "run", return_value=completed
        ) as run, mock.patch.object(notifier.time, "sleep") as sleep:
            self.assertEqual(notifier.play_sequence(Path("/sound.aiff"), 2, 1.0), 0)
        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(notifier.PLAYBACK_GAP_SECONDS)


class DesktopEventTests(unittest.TestCase):
    @staticmethod
    def approval_record(call_id: str) -> dict[str, object]:
        return {
            "type": "response_item",
            "payload": {
                "type": "custom_tool_call",
                "name": "exec",
                "call_id": call_id,
                "input": (
                    'const r = await tools.exec_command({'
                    '"cmd":"printf super-secret",'
                    '"workdir":"/work/Honzon",'
                    '"sandbox_permissions":"require_escalated",'
                    '"justification":"network access required"});'
                ),
            },
        }

    @staticmethod
    def completion_record(turn_id: str) -> dict[str, object]:
        return {
            "type": "event_msg",
            "payload": {
                "type": "task_complete",
                "turn_id": turn_id,
                "last_agent_message": "Done",
            },
        }

    def test_extracts_desktop_approval_without_command(self) -> None:
        parsed = notifier.desktop_approval_from_record(self.approval_record("call-123"))
        self.assertIsNotNone(parsed)
        call_id, payload = parsed
        self.assertEqual(call_id, "call-123")
        self.assertEqual(payload["cwd"], "/work/Honzon")
        self.assertEqual(payload["tool_input"]["description"], "network access required")
        self.assertNotIn("super-secret", json.dumps(payload))

    def test_extracts_desktop_completion(self) -> None:
        parsed = notifier.desktop_completion_from_record(
            self.completion_record("turn-123")
        )
        self.assertEqual(
            parsed,
            (
                "turn-123",
                {"hook_event_name": "Stop", "last_assistant_message": "Done"},
            ),
        )

    def test_watcher_skips_history_and_plays_new_events_once(self) -> None:
        played: list[str] = []

        def fake_play(payload: dict[str, object], _config: dict[str, object]) -> Path:
            played.append(str(payload["hook_event_name"]))
            return Path("/sound.aiff")

        with tempfile.TemporaryDirectory() as temporary:
            sessions = Path(temporary)
            day = sessions / "2026" / "08" / "11"
            day.mkdir(parents=True)
            rollout = day / "rollout-test.jsonl"
            records = [
                {
                    "type": "session_meta",
                    "payload": {
                        "cwd": "/work/Honzon",
                        "originator": "Codex Desktop",
                    },
                },
                self.approval_record("old-call"),
            ]
            rollout.write_text(
                "".join(json.dumps(record) + "\n" for record in records),
                encoding="utf-8",
            )
            watcher = notifier.DesktopEventWatcher(sessions, {}, play=fake_play)
            watcher.initialize()
            self.assertEqual(watcher.poll(), 0)
            with rollout.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(self.approval_record("new-call")) + "\n")
                handle.write(json.dumps(self.completion_record("new-turn")) + "\n")
            self.assertEqual(watcher.poll(), 2)
            self.assertEqual(watcher.poll(), 0)
        self.assertEqual(played, ["PermissionRequest", "Stop"])

    def test_watcher_ignores_non_desktop_rollout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            sessions = Path(temporary)
            day = sessions / "2026" / "08" / "11"
            day.mkdir(parents=True)
            rollout = day / "rollout-cli.jsonl"
            rollout.write_text(
                json.dumps(
                    {
                        "type": "session_meta",
                        "payload": {"originator": "codex_cli_rs"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            played = mock.Mock()
            watcher = notifier.DesktopEventWatcher(sessions, {}, play=played)
            watcher.initialize()
            with rollout.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(self.completion_record("turn-cli")) + "\n")
            self.assertEqual(watcher.poll(), 0)
            played.assert_not_called()


class InstallTests(unittest.TestCase):
    def test_merge_preserves_unrelated_hooks_and_migrates_legacy(self) -> None:
        data = {
            "hooks": {
                "PermissionRequest": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": '"/old/codex-approval-push" hook',
                            }
                        ]
                    }
                ],
                "Stop": [{"hooks": [{"type": "command", "command": "/existing"}]}],
            }
        }
        notifier.merge_hooks(data, Path("/opt/homebrew/bin/codex-notify"))
        notifier.merge_hooks(data, Path("/opt/homebrew/bin/codex-notify"))
        serialized = json.dumps(data)
        self.assertNotIn("codex-approval-push", serialized)
        self.assertEqual(serialized.count("codex-notify"), 2)
        self.assertIn("/existing", serialized)

    def test_remove_preserves_unrelated_hooks(self) -> None:
        data = {"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "/existing"},
            {"type": "command", "command": '"/bin/codex-notify" hook'},
        ]}]}}
        self.assertTrue(notifier.remove_our_hooks(data))
        self.assertEqual(
            data,
            {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/existing"}]}]}},
        )

    def test_write_hooks_creates_private_file_and_backup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / ".codex" / "hooks.json"
            self.assertIsNone(notifier.write_hooks(path, {"hooks": {}}))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            backup = notifier.write_hooks(path, {"hooks": {"Stop": []}})
            self.assertIsNotNone(backup)
            self.assertTrue(backup.is_file())


if __name__ == "__main__":
    unittest.main()
