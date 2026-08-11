#!/usr/bin/env python3
"""Play local macOS sounds for Codex approvals and completed turns."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
from typing import Any, Mapping, Optional


VERSION = "0.2.1"
MAX_STDIN_BYTES = 1024 * 1024
DEFAULT_APPROVAL_SOUND = "/System/Library/Sounds/Funk.aiff"
DEFAULT_COMPLETION_SOUND = "/System/Library/Sounds/Hero.aiff"
DEFAULT_APPROVAL_REPEATS = 1
DEFAULT_COMPLETION_REPEATS = 1
DEFAULT_VOLUME = 1.0
PLAYBACK_GAP_SECONDS = 0.18
SUPPORTED_EVENTS = {"PermissionRequest", "Stop"}
DESKTOP_APPROVAL_MARKER = re.compile(
    r'"sandbox_permissions"\s*:\s*"require_escalated"'
)
LEGACY_EXECUTABLE_NAMES = {"codex-approval-push", "codex-notify"}


class NotifyError(RuntimeError):
    """A safe-to-display configuration or runtime error."""


def default_codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()


def default_config_path() -> Path:
    override = os.environ.get("CODEX_NOTIFY_CONFIG")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "codex-notify" / "config.json"


def default_sessions_root() -> Path:
    return default_codex_home() / "sessions"


def load_config(path: Optional[Path] = None) -> dict[str, Any]:
    config_path = path or default_config_path()
    config: dict[str, Any] = {
        "approval_sound": DEFAULT_APPROVAL_SOUND,
        "completion_sound": DEFAULT_COMPLETION_SOUND,
        "approval_repeats": DEFAULT_APPROVAL_REPEATS,
        "completion_repeats": DEFAULT_COMPLETION_REPEATS,
        "approval_volume": DEFAULT_VOLUME,
        "completion_volume": DEFAULT_VOLUME,
        "notify_approval": True,
        "notify_completion": True,
    }
    if config_path.exists():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise NotifyError(f"cannot read config {config_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise NotifyError(f"config must contain a JSON object: {config_path}")
        config.update(loaded)

    env_map = {
        "CODEX_NOTIFY_APPROVAL_SOUND": "approval_sound",
        "CODEX_NOTIFY_COMPLETION_SOUND": "completion_sound",
        "CODEX_NOTIFY_APPROVAL_REPEATS": "approval_repeats",
        "CODEX_NOTIFY_COMPLETION_REPEATS": "completion_repeats",
        "CODEX_NOTIFY_APPROVAL_VOLUME": "approval_volume",
        "CODEX_NOTIFY_COMPLETION_VOLUME": "completion_volume",
    }
    for env_name, key in env_map.items():
        if os.environ.get(env_name):
            config[key] = os.environ[env_name]
    return config


def resolve_sound(value: Any, fallback: str) -> Path:
    configured = str(value or fallback).strip() or fallback
    candidate = Path(configured).expanduser()
    if not candidate.is_absolute():
        filename = configured if configured.endswith(".aiff") else f"{configured}.aiff"
        candidate = Path("/System/Library/Sounds") / filename
    return candidate


def sound_for(payload: Mapping[str, Any], config: Mapping[str, Any]) -> Path:
    if payload.get("hook_event_name") == "Stop":
        return resolve_sound(config.get("completion_sound"), DEFAULT_COMPLETION_SOUND)
    return resolve_sound(config.get("approval_sound"), DEFAULT_APPROVAL_SOUND)


def event_enabled(payload: Mapping[str, Any], config: Mapping[str, Any]) -> bool:
    event = payload.get("hook_event_name")
    if event == "PermissionRequest":
        return bool(config.get("notify_approval", True))
    if event == "Stop":
        return bool(config.get("notify_completion", True))
    return False


def playback_settings(
    payload: Mapping[str, Any], config: Mapping[str, Any]
) -> tuple[int, float]:
    completion = payload.get("hook_event_name") == "Stop"
    prefix = "completion" if completion else "approval"
    default_repeats = (
        DEFAULT_COMPLETION_REPEATS if completion else DEFAULT_APPROVAL_REPEATS
    )
    try:
        repeats = int(config.get(f"{prefix}_repeats", default_repeats))
    except (TypeError, ValueError) as exc:
        raise NotifyError(f"{prefix}_repeats must be an integer") from exc
    try:
        volume = float(config.get(f"{prefix}_volume", DEFAULT_VOLUME))
    except (TypeError, ValueError) as exc:
        raise NotifyError(f"{prefix}_volume must be a number") from exc
    if not 1 <= repeats <= 5:
        raise NotifyError(f"{prefix}_repeats must be between 1 and 5")
    if not 0.0 <= volume <= 1.0:
        raise NotifyError(f"{prefix}_volume must be between 0.0 and 1.0")
    return repeats, volume


def play_sequence(sound: Path, repeats: int, volume: float) -> int:
    afplay = Path("/usr/bin/afplay")
    for index in range(repeats):
        try:
            result = subprocess.run(
                [str(afplay), "--volume", str(volume), str(sound)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except OSError as exc:
            raise NotifyError(f"cannot play {sound}: {exc}") from exc
        if result.returncode != 0:
            return result.returncode
        if index + 1 < repeats:
            time.sleep(PLAYBACK_GAP_SECONDS)
    return 0


def play_event(payload: Mapping[str, Any], config: Mapping[str, Any]) -> Path:
    if not event_enabled(payload, config):
        return Path()
    afplay = Path("/usr/bin/afplay")
    sound = sound_for(payload, config)
    repeats, volume = playback_settings(payload, config)
    if not afplay.is_file():
        raise NotifyError("/usr/bin/afplay is unavailable; codex-notify requires macOS")
    if not sound.is_file():
        raise NotifyError(f"sound file does not exist: {sound}")
    try:
        subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "_play",
                str(sound),
                str(repeats),
                str(volume),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise NotifyError(f"cannot play {sound}: {exc}") from exc
    return sound


def read_payload(stream: Any = sys.stdin) -> dict[str, Any]:
    if hasattr(stream, "buffer"):
        raw: Any = stream.buffer.read(MAX_STDIN_BYTES + 1)
    else:
        raw = stream.read(MAX_STDIN_BYTES + 1)
    if isinstance(raw, bytes):
        if len(raw) > MAX_STDIN_BYTES:
            raise NotifyError("hook payload is too large")
        raw = raw.decode("utf-8")
    elif len(raw.encode("utf-8")) > MAX_STDIN_BYTES:
        raise NotifyError("hook payload is too large")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise NotifyError(f"invalid hook JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise NotifyError("hook payload must be a JSON object")
    return payload


def synthetic_payload(event: str, cwd: Optional[str] = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "cwd": cwd or os.getcwd(),
        "hook_event_name": event,
    }
    if event == "PermissionRequest":
        payload.update(
            {
                "tool_name": "Bash",
                "tool_input": {"description": "local sound test"},
            }
        )
    else:
        payload["last_assistant_message"] = "Local completion sound test."
    return payload


def _javascript_json_string(input_text: str, field: str) -> Optional[str]:
    pattern = re.compile(
        rf'"{re.escape(field)}"\s*:\s*("(?:\\.|[^"\\])*")'
    )
    match = pattern.search(input_text)
    if not match:
        return None
    try:
        value = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, str) else None


def desktop_approval_from_record(
    record: Mapping[str, Any], fallback_cwd: str = ""
) -> Optional[tuple[str, dict[str, Any]]]:
    if record.get("type") != "response_item":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    if payload.get("type") != "custom_tool_call" or payload.get("name") != "exec":
        return None
    input_text = payload.get("input")
    if not isinstance(input_text, str) or "tools.exec_command" not in input_text:
        return None
    if not DESKTOP_APPROVAL_MARKER.search(input_text):
        return None
    call_id = str(payload.get("call_id") or payload.get("id") or "")
    if not call_id:
        return None
    return call_id, {
        "cwd": _javascript_json_string(input_text, "workdir")
        or fallback_cwd
        or os.getcwd(),
        "hook_event_name": "PermissionRequest",
        "tool_name": "Bash",
        "tool_input": {
            "description": _javascript_json_string(input_text, "justification")
            or "command requires permission"
        },
    }


def _rollout_metadata(path: Path) -> tuple[str, str]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            for _ in range(20):
                line = handle.readline()
                if not line:
                    break
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("type") != "session_meta":
                    continue
                payload = record.get("payload", {})
                if isinstance(payload, dict):
                    return str(payload.get("cwd", "")), str(
                        payload.get("originator", "")
                    )
    except OSError:
        pass
    return "", ""


def desktop_completion_from_record(
    record: Mapping[str, Any]
) -> Optional[tuple[str, dict[str, Any]]]:
    if record.get("type") != "event_msg":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict) or payload.get("type") != "task_complete":
        return None
    turn_id = str(payload.get("turn_id") or "")
    if not turn_id:
        return None
    return turn_id, {
        "hook_event_name": "Stop",
        "last_assistant_message": str(payload.get("last_agent_message") or ""),
    }


class DesktopEventWatcher:
    """Watch Desktop approval/completion records without replaying history."""

    def __init__(
        self, sessions_root: Path, config: Mapping[str, Any], play=play_event
    ) -> None:
        self.sessions_root = sessions_root
        self.config = config
        self.play = play
        self.offsets: dict[Path, int] = {}
        self.buffers: dict[Path, bytes] = {}
        self.rollout_cwds: dict[Path, str] = {}
        self.desktop_files: set[Path] = set()
        self.seen: set[str] = set()
        self.seen_order: list[str] = []

    def _files(self) -> list[Path]:
        if not self.sessions_root.exists():
            return []
        return list(self.sessions_root.glob("*/*/*/rollout-*.jsonl"))

    def initialize(self) -> None:
        for path in self._files():
            try:
                self.offsets[path] = path.stat().st_size
            except OSError:
                continue
            cwd, originator = _rollout_metadata(path)
            self.rollout_cwds[path] = cwd
            if originator == "Codex Desktop":
                self.desktop_files.add(path)

    def _remember(self, call_id: str) -> bool:
        if call_id in self.seen:
            return False
        self.seen.add(call_id)
        self.seen_order.append(call_id)
        if len(self.seen_order) > 1000:
            self.seen.discard(self.seen_order.pop(0))
        return True

    def poll(self) -> int:
        played = 0
        for path in self._files():
            if path not in self.offsets:
                self.offsets[path] = 0
                cwd, originator = _rollout_metadata(path)
                self.rollout_cwds[path] = cwd
                if originator == "Codex Desktop":
                    self.desktop_files.add(path)
            if path not in self.desktop_files:
                continue
            try:
                size = path.stat().st_size
                if size < self.offsets[path]:
                    self.offsets[path] = 0
                    self.buffers[path] = b""
                with path.open("rb") as handle:
                    handle.seek(self.offsets[path])
                    chunk = handle.read()
                    self.offsets[path] = handle.tell()
            except OSError:
                continue
            if not chunk:
                continue
            lines = (self.buffers.get(path, b"") + chunk).split(b"\n")
            self.buffers[path] = lines.pop()
            for raw_line in lines:
                if not raw_line:
                    continue
                try:
                    record = json.loads(raw_line)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                parsed = desktop_approval_from_record(
                    record, self.rollout_cwds.get(path, "")
                ) or desktop_completion_from_record(record)
                if not parsed:
                    continue
                event_id, event = parsed
                if not self._remember(event_id):
                    continue
                try:
                    sound = self.play(event, self.config)
                except NotifyError as exc:
                    print(
                        f"{datetime.now(timezone.utc).isoformat()} "
                        f"Desktop sound failed: {exc}",
                        file=sys.stderr,
                        flush=True,
                    )
                    continue
                print(
                    f"{datetime.now(timezone.utc).isoformat()} "
                    f"Desktop {event['hook_event_name']} sound: {sound}",
                    flush=True,
                )
                played += 1
        return played


def watch_desktop(
    sessions_root: Path,
    config: Mapping[str, Any],
    poll_interval: float,
    once: bool = False,
) -> int:
    watcher = DesktopEventWatcher(sessions_root, config)
    watcher.initialize()
    print(f"Watching Codex Desktop events under {sessions_root}", flush=True)
    while True:
        watcher.poll()
        if once:
            return 0
        time.sleep(poll_interval)


def load_hooks(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"description": "User-level Codex lifecycle hooks", "hooks": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise NotifyError(f"cannot parse existing {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise NotifyError(f"existing {path} must contain a JSON object")
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise NotifyError(f"existing {path} has a non-object 'hooks' value")
    return data


def is_our_handler(handler: Any) -> bool:
    if not isinstance(handler, dict):
        return False
    command = str(handler.get("command", ""))
    try:
        parts = shlex.split(command)
    except ValueError:
        return False
    return (
        len(parts) == 2
        and Path(parts[0]).name in LEGACY_EXECUTABLE_NAMES
        and parts[1] == "hook"
    )


def remove_our_hooks(data: dict[str, Any]) -> bool:
    changed = False
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        return False
    for event in ("PermissionRequest", "Stop"):
        groups = hooks.get(event)
        if not isinstance(groups, list):
            continue
        kept_groups: list[Any] = []
        for group in groups:
            if not isinstance(group, dict):
                kept_groups.append(group)
                continue
            handlers = group.get("hooks")
            if not isinstance(handlers, list):
                kept_groups.append(group)
                continue
            kept_handlers = [handler for handler in handlers if not is_our_handler(handler)]
            if len(kept_handlers) != len(handlers):
                changed = True
            if kept_handlers:
                updated = dict(group)
                updated["hooks"] = kept_handlers
                kept_groups.append(updated)
        if kept_groups:
            hooks[event] = kept_groups
        elif event in hooks:
            del hooks[event]
    return changed


def merge_hooks(data: dict[str, Any], executable: Path) -> bool:
    changed = remove_our_hooks(data)
    command = f"{shlex.quote(str(executable))} hook"
    specs = {
        "PermissionRequest": "Playing Codex approval sound",
        "Stop": "Playing Codex completion sound",
    }
    hooks = data["hooks"]
    for event, status in specs.items():
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list):
            raise NotifyError(f"existing {event} hooks must be an array")
        groups.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": command,
                        "timeout": 5,
                        "statusMessage": status,
                    }
                ]
            }
        )
        changed = True
    return changed


def write_hooks(path: Path, data: Mapping[str, Any]) -> Optional[Path]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup: Optional[Path] = None
    if path.exists():
        backup = path.with_name(f"hooks.json.backup-{int(time.time())}")
        shutil.copy2(path, backup)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.chmod(0o600)
    os.replace(temporary, path)
    return backup


def current_executable() -> Path:
    override = os.environ.get("CODEX_NOTIFY_EXECUTABLE")
    if override:
        return Path(override).expanduser().absolute()
    installed = shutil.which("codex-notify")
    if installed:
        return Path(installed).absolute()
    return Path(sys.argv[0]).expanduser().absolute()


def install_hooks(codex_home: Path, executable: Path, dry_run: bool) -> int:
    hooks_path = codex_home / "hooks.json"
    hooks = load_hooks(hooks_path)
    merge_hooks(hooks, executable)
    if dry_run:
        print(json.dumps(hooks, ensure_ascii=False, indent=2))
        return 0
    backup = write_hooks(hooks_path, hooks)
    print(f"Installed hooks: {hooks_path}")
    if backup:
        print(f"Backup: {backup}")
    print("Restart Codex, then review and trust the changed hooks with /hooks in Codex CLI.")
    print("For Desktop approvals, run: brew services start codex-notify")
    return 0


def uninstall_hooks(codex_home: Path, dry_run: bool) -> int:
    hooks_path = codex_home / "hooks.json"
    hooks = load_hooks(hooks_path)
    changed = remove_our_hooks(hooks)
    if not changed:
        print("No codex-notify hooks are installed.")
        return 0
    if dry_run:
        print(json.dumps(hooks, ensure_ascii=False, indent=2))
        return 0
    backup = write_hooks(hooks_path, hooks)
    print(f"Removed codex-notify hooks from {hooks_path}")
    if backup:
        print(f"Backup: {backup}")
    print("If enabled, stop the watcher with: brew services stop codex-notify")
    return 0


def doctor(codex_home: Path, config: Mapping[str, Any]) -> int:
    checks = [
        ("macOS afplay", Path("/usr/bin/afplay").is_file()),
        ("approval sound", sound_for(synthetic_payload("PermissionRequest"), config).is_file()),
        ("completion sound", sound_for(synthetic_payload("Stop"), config).is_file()),
    ]
    hooks_path = codex_home / "hooks.json"
    try:
        hooks = load_hooks(hooks_path)
        permission = any(
            is_our_handler(handler)
            for group in hooks.get("hooks", {}).get("PermissionRequest", [])
            if isinstance(group, dict)
            for handler in group.get("hooks", [])
        )
        stop = any(
            is_our_handler(handler)
            for group in hooks.get("hooks", {}).get("Stop", [])
            if isinstance(group, dict)
            for handler in group.get("hooks", [])
        )
    except (NotifyError, TypeError):
        permission = stop = False
    checks.extend(
        [("PermissionRequest hook", permission), ("Stop hook", stop)]
    )
    for label, ok in checks:
        print(f"{'ok' if ok else 'missing'}: {label}")
    print(f"host: {socket.gethostname()}")
    return 0 if all(ok for _, ok in checks) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    parser.add_argument("--config", type=Path, help="optional config JSON path")
    subparsers = parser.add_subparsers(dest="command", required=True)

    play_parser = subparsers.add_parser("_play", help=argparse.SUPPRESS)
    play_parser.add_argument("sound", type=Path)
    play_parser.add_argument("repeats", type=int)
    play_parser.add_argument("volume", type=float)

    subparsers.add_parser("hook", help="read a Codex hook payload from stdin")
    test_parser = subparsers.add_parser("test", help="play one test sound")
    test_parser.add_argument("event", choices=("approval", "completion"))

    watch_parser = subparsers.add_parser(
        "watch", help="watch Desktop sessions for host-layer approvals"
    )
    watch_parser.add_argument("--sessions-root", type=Path)
    watch_parser.add_argument("--poll-interval", type=float, default=0.5)
    watch_parser.add_argument("--once", action="store_true", help=argparse.SUPPRESS)

    for name in ("install", "uninstall"):
        action = subparsers.add_parser(name, help=f"{name} Codex lifecycle hooks")
        action.add_argument("--codex-home", type=Path, default=default_codex_home())
        action.add_argument("--dry-run", action="store_true")
        if name == "install":
            action.add_argument("--executable", type=Path)

    doctor_parser = subparsers.add_parser("doctor", help="check local setup")
    doctor_parser.add_argument("--codex-home", type=Path, default=default_codex_home())
    subparsers.add_parser("sounds", help="list built-in macOS sounds")
    return parser


def run(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "_play":
        return play_sequence(args.sound, args.repeats, args.volume)
    config_path = args.config.expanduser() if args.config else default_config_path()
    config = load_config(config_path)

    if args.command == "hook":
        payload = read_payload()
        event = payload.get("hook_event_name")
        if event in SUPPORTED_EVENTS:
            play_event(payload, config)
        if event == "Stop":
            print("{}")
        return 0
    if args.command == "test":
        event = "PermissionRequest" if args.event == "approval" else "Stop"
        sound = play_event(synthetic_payload(event), config)
        print(f"Played {args.event} sound: {sound}")
        return 0
    if args.command == "watch":
        if args.poll_interval <= 0:
            raise NotifyError("poll interval must be greater than zero")
        sessions_root = (
            args.sessions_root.expanduser()
            if args.sessions_root
            else default_sessions_root()
        )
        return watch_desktop(sessions_root, config, args.poll_interval, args.once)
    if args.command == "install":
        executable = (
            args.executable.expanduser().absolute()
            if args.executable
            else current_executable()
        )
        return install_hooks(args.codex_home.expanduser(), executable, args.dry_run)
    if args.command == "uninstall":
        return uninstall_hooks(args.codex_home.expanduser(), args.dry_run)
    if args.command == "doctor":
        return doctor(args.codex_home.expanduser(), config)
    if args.command == "sounds":
        sounds_dir = Path("/System/Library/Sounds")
        for sound in sorted(sounds_dir.glob("*.aiff")):
            print(sound.stem)
        return 0
    raise NotifyError(f"unknown command: {args.command}")


def main() -> None:
    try:
        raise SystemExit(run())
    except (NotifyError, ValueError) as exc:
        print(f"codex-notify: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
