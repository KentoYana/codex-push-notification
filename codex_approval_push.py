#!/usr/bin/env python3
"""Send Codex PermissionRequest hooks to one iPad through Pushover.

This file is intentionally dependency-free so it can be installed on each Mac
without creating a Python environment. Hook JSON is read from stdin. The hook
never returns an approval decision; Codex's normal approval UI remains in
control.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys
import time
from typing import Any, Mapping, Optional
from urllib import error, parse, request


DEFAULT_API_BASE = "https://api.pushover.net/1"
DEFAULT_TIMEOUT_SECONDS = 5.0
MAX_STDIN_BYTES = 1024 * 1024
TITLE = "🔐 Codex approval required"
DESKTOP_APPROVAL_MARKER = re.compile(
    r'"sandbox_permissions"\s*:\s*"require_escalated"'
)


class PushError(RuntimeError):
    """A safe-to-display configuration or delivery error."""


def default_config_path() -> Path:
    override = os.environ.get("CODEX_APPROVAL_PUSH_CONFIG")
    if override:
        return Path(override).expanduser()
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_config).expanduser() if xdg_config else Path.home() / ".config"
    return base / "codex-approval-push" / "config.json"


def default_sessions_root() -> Path:
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    return codex_home.expanduser() / "sessions"


def load_config(path: Optional[Path] = None) -> dict[str, Any]:
    config_path = path or default_config_path()
    config: dict[str, Any] = {}
    if config_path.exists():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PushError(f"cannot read config {config_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise PushError(f"config must contain a JSON object: {config_path}")
        config.update(loaded)

    env_map = {
        "PUSHOVER_APP_TOKEN": "pushover_token",
        "PUSHOVER_USER_KEY": "pushover_user_key",
        "PUSHOVER_DEVICE": "pushover_device",
        "CODEX_APPROVAL_HOST_LABEL": "host_label",
    }
    for env_name, config_name in env_map.items():
        value = os.environ.get(env_name)
        if value:
            config[config_name] = value

    required = ("pushover_token", "pushover_user_key", "pushover_device")
    missing = [key for key in required if not str(config.get(key, "")).strip()]
    if missing:
        joined = ", ".join(missing)
        raise PushError(
            f"missing {joined}; run 'codex-approval-push configure' "
            f"or set the documented environment variables"
        )
    return config


def _clean_line(value: Any, fallback: str, limit: int = 240) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ").strip()
    if not text:
        text = fallback
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def project_name(cwd: str, config: Mapping[str, Any]) -> str:
    aliases = config.get("project_aliases", {})
    if isinstance(aliases, dict):
        normalized = str(Path(cwd).expanduser().resolve(strict=False))
        for candidate, alias in aliases.items():
            candidate_normalized = str(Path(str(candidate)).expanduser().resolve(strict=False))
            if normalized == candidate_normalized:
                return _clean_line(alias, Path(cwd).name or cwd)
    return _clean_line(Path(cwd).name, cwd or "unknown")


def reason_for(payload: Mapping[str, Any]) -> str:
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict) and tool_input.get("description"):
        return _clean_line(tool_input["description"], "approval required")
    tool = payload.get("tool_name")
    fallbacks = {
        "Bash": "command requires permission",
        "apply_patch": "file change requires permission",
    }
    return fallbacks.get(str(tool), "tool requires permission")


def format_notification(
    payload: Mapping[str, Any], config: Mapping[str, Any]
) -> tuple[str, str]:
    cwd = _clean_line(payload.get("cwd"), os.getcwd(), limit=1024)
    project = project_name(cwd, config)
    host = _clean_line(config.get("host_label") or socket.gethostname(), "unknown")
    tool = _clean_line(payload.get("tool_name"), "unknown")
    reason = reason_for(payload)
    message = "\n".join(
        (
            f"Project: {project}",
            f"Host: {host}",
            f"Tool: {tool}",
            f"Reason: {reason}",
        )
    )
    return TITLE, message[:1024]


def post_form(
    endpoint: str, fields: Mapping[str, Any], timeout: float = DEFAULT_TIMEOUT_SECONDS
) -> dict[str, Any]:
    encoded = parse.urlencode({key: str(value) for key, value in fields.items()}).encode()
    req = request.Request(
        f"{DEFAULT_API_BASE}/{endpoint}",
        data=encoded,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "codex-approval-push/1.0",
        },
    )
    try:
        with request.urlopen(req, timeout=timeout) as response:
            raw = response.read(64 * 1024)
    except error.HTTPError as exc:
        try:
            detail = json.loads(exc.read(64 * 1024)).get("errors", [])
        except (json.JSONDecodeError, AttributeError):
            detail = []
        suffix = f": {'; '.join(map(str, detail))}" if detail else ""
        raise PushError(f"Pushover HTTP {exc.code}{suffix}") from exc
    except (error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise PushError(f"cannot reach Pushover: {reason}") from exc

    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PushError("Pushover returned invalid JSON") from exc
    if not isinstance(decoded, dict):
        raise PushError("Pushover returned an invalid response")
    return decoded


def validate_ipad(config: Mapping[str, Any]) -> list[str]:
    token = str(config["pushover_token"])
    user = str(config["pushover_user_key"])
    device = str(config["pushover_device"])
    result = post_form(
        "users/validate.json",
        {"token": token, "user": user, "device": device},
    )
    devices = result.get("devices", [])
    if result.get("status") != 1 or not isinstance(devices, list) or device not in devices:
        errors = result.get("errors", [])
        detail = f" ({'; '.join(map(str, errors))})" if errors else ""
        raise PushError(
            f"target device '{device}' is not active; refusing to send to avoid "
            f"Pushover's all-device fallback{detail}"
        )
    return [str(item) for item in devices]


def send_notification(
    payload: Mapping[str, Any], config: Mapping[str, Any]
) -> str:
    # Pushover falls back to every active device when an invalid device is sent.
    # Validate immediately before every message so a typo/rename fails closed.
    validate_ipad(config)
    title, message = format_notification(payload, config)
    fields: dict[str, Any] = {
        "token": config["pushover_token"],
        "user": config["pushover_user_key"],
        "device": config["pushover_device"],
        "title": title,
        "message": message,
        "priority": int(config.get("priority", 1)),
    }
    sound = str(config.get("sound", "")).strip()
    if sound:
        fields["sound"] = sound
    ttl = config.get("ttl")
    if ttl is not None:
        fields["ttl"] = int(ttl)

    result = post_form("messages.json", fields)
    if result.get("status") != 1:
        errors = result.get("errors", [])
        detail = "; ".join(map(str, errors)) or "unknown API error"
        raise PushError(f"Pushover rejected notification: {detail}")
    return str(result.get("request", "unknown"))


def read_payload(stream: Any = sys.stdin) -> dict[str, Any]:
    raw = stream.buffer.read(MAX_STDIN_BYTES + 1) if hasattr(stream, "buffer") else stream.read(MAX_STDIN_BYTES + 1)
    if isinstance(raw, bytes):
        if len(raw) > MAX_STDIN_BYTES:
            raise PushError("hook payload is too large")
        raw = raw.decode("utf-8")
    elif len(raw.encode("utf-8")) > MAX_STDIN_BYTES:
        raise PushError("hook payload is too large")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PushError(f"invalid hook JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise PushError("hook payload must be a JSON object")
    return payload


def test_payload(config: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "cwd": os.getcwd(),
        "hook_event_name": "PermissionRequest",
        "tool_name": "Bash",
        "tool_input": {"description": "end-to-end test notification"},
    }


def _javascript_json_string(input_text: str, field: str) -> Optional[str]:
    """Extract one JSON-encoded string value from a Functions exec script."""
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
    """Convert a Desktop Functions escalation record into hook-shaped data.

    ChatGPT/Codex Desktop currently surfaces some command approvals in its host
    layer instead of the lifecycle PermissionRequest hook. The request is first
    persisted as a custom `exec` tool call. We only use the explicit escalation
    marker, cwd, and human-readable justification; command text is never copied
    into the push payload.
    """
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
    cwd = _javascript_json_string(input_text, "workdir") or fallback_cwd or os.getcwd()
    reason = _javascript_json_string(input_text, "justification")
    approval: dict[str, Any] = {
        "cwd": cwd,
        "hook_event_name": "PermissionRequest",
        "tool_name": "Bash",
        "tool_input": {
            "description": reason or "command requires permission",
        },
    }
    return call_id, approval


def _rollout_cwd(path: Path) -> str:
    """Read only the beginning of a rollout to obtain its session cwd."""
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
                if record.get("type") == "session_meta":
                    payload = record.get("payload", {})
                    if isinstance(payload, dict) and payload.get("cwd"):
                        return str(payload["cwd"])
    except OSError:
        return ""
    return ""


class DesktopApprovalWatcher:
    """Incrementally watch Desktop rollout files without replaying history."""

    def __init__(self, sessions_root: Path, config: Mapping[str, Any]) -> None:
        self.sessions_root = sessions_root
        self.config = config
        self.offsets: dict[Path, int] = {}
        self.buffers: dict[Path, bytes] = {}
        self.rollout_cwds: dict[Path, str] = {}
        self.seen: set[str] = set()
        self.seen_order: list[str] = []

    def initialize(self) -> None:
        for path in self._files():
            try:
                self.offsets[path] = path.stat().st_size
            except OSError:
                continue
            self.rollout_cwds[path] = _rollout_cwd(path)

    def _files(self) -> list[Path]:
        if not self.sessions_root.exists():
            return []
        return list(self.sessions_root.glob("*/*/*/rollout-*.jsonl"))

    def _remember(self, call_id: str) -> bool:
        if call_id in self.seen:
            return False
        self.seen.add(call_id)
        self.seen_order.append(call_id)
        if len(self.seen_order) > 1000:
            expired = self.seen_order.pop(0)
            self.seen.discard(expired)
        return True

    def poll(self) -> int:
        delivered = 0
        for path in self._files():
            if path not in self.offsets:
                self.offsets[path] = 0
                self.rollout_cwds[path] = _rollout_cwd(path)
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

            data = self.buffers.get(path, b"") + chunk
            lines = data.split(b"\n")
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
                )
                if not parsed:
                    continue
                call_id, approval = parsed
                if not self._remember(call_id):
                    continue
                try:
                    request_id = send_notification(approval, self.config)
                except (PushError, ValueError) as exc:
                    print(
                        f"{datetime.now(timezone.utc).isoformat()} "
                        f"desktop approval notification failed: {exc}",
                        file=sys.stderr,
                        flush=True,
                    )
                    continue
                print(
                    f"{datetime.now(timezone.utc).isoformat()} "
                    f"desktop approval notification sent; request={request_id}",
                    flush=True,
                )
                delivered += 1
        return delivered


def watch_desktop(
    sessions_root: Path,
    config: Mapping[str, Any],
    poll_interval: float,
    once: bool = False,
) -> int:
    watcher = DesktopApprovalWatcher(sessions_root, config)
    watcher.initialize()
    print(f"Watching Codex Desktop approvals under {sessions_root}", flush=True)
    while True:
        watcher.poll()
        if once:
            return 0
        time.sleep(poll_interval)


def write_config(path: Path) -> None:
    print(f"Writing secure Pushover configuration to {path}")
    token = getpass.getpass("Pushover application API token: ").strip()
    user = getpass.getpass("Pushover user key: ").strip()
    device = input("iPad device name (for example codex-ipad): ").strip()
    host = input(f"Host label [{socket.gethostname()}]: ").strip() or socket.gethostname()
    if not token or not user or not device:
        raise PushError("token, user key, and iPad device name are required")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = {
        "pushover_token": token,
        "pushover_user_key": user,
        "pushover_device": device,
        "priority": 1,
        "sound": "pushover",
        "host_label": host,
        "project_aliases": {},
    }
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("hook", "watch", "test", "validate", "render", "configure"),
        nargs="?",
        default="hook",
    )
    parser.add_argument("--config", type=Path, help="override config JSON path")
    parser.add_argument(
        "--sessions-root",
        type=Path,
        help="override Codex sessions directory for Desktop watch mode",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=0.5,
        help="Desktop watcher polling interval in seconds (default: 0.5)",
    )
    parser.add_argument("--once", action="store_true", help=argparse.SUPPRESS)
    return parser


def run(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    config_path = args.config.expanduser() if args.config else default_config_path()
    if args.command == "configure":
        write_config(config_path)
        print("Configuration saved. Run 'codex-approval-push validate' next.")
        return 0

    config = load_config(config_path)
    if args.command == "watch":
        if args.poll_interval <= 0:
            raise PushError("poll interval must be greater than zero")
        sessions_root = (
            args.sessions_root.expanduser()
            if args.sessions_root
            else default_sessions_root()
        )
        return watch_desktop(sessions_root, config, args.poll_interval, args.once)
    if args.command == "validate":
        devices = validate_ipad(config)
        print(f"iPad target validated: {config['pushover_device']} ({', '.join(devices)})")
        return 0

    if args.command == "test":
        request_id = send_notification(test_payload(config), config)
        print(f"test notification accepted for iPad; request={request_id}")
        return 0

    payload = read_payload()
    if args.command == "render":
        title, message = format_notification(payload, config)
        print(f"{title}\n\n{message}")
        return 0
    if payload.get("hook_event_name") != "PermissionRequest":
        return 0
    send_notification(payload, config)
    # Empty stdout is intentional: do not approve or deny the Codex request.
    return 0


def main() -> None:
    try:
        raise SystemExit(run())
    except (PushError, ValueError) as exc:
        print(f"codex-approval-push: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
