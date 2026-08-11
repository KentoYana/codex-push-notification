#!/usr/bin/env python3
"""Install the notifier and merge a user-level PermissionRequest hook."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
from typing import Any, Optional


HOOK_MATCHER = ".*"
STATUS_MESSAGE = "Notifying approval iPad"
LAUNCH_AGENT_LABEL = "com.openai.codex-approval-push-watcher"


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument(
        "--bin-dir",
        type=Path,
        default=Path.home() / ".local" / "bin",
        help="installation directory (default: ~/.local/bin)",
    )
    result.add_argument(
        "--codex-home",
        type=Path,
        default=Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")),
        help="Codex configuration directory (default: $CODEX_HOME or ~/.codex)",
    )
    result.add_argument("--dry-run", action="store_true")
    result.add_argument(
        "--no-desktop-watcher",
        action="store_true",
        help="do not install the macOS Codex Desktop watcher LaunchAgent",
    )
    return result


def launch_agent_plist(executable: Path, log_path: Path) -> str:
    import plistlib

    data = {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [str(executable), "watch"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Background",
        "ThrottleInterval": 5,
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
    }
    return plistlib.dumps(data, fmt=plistlib.FMT_XML).decode("utf-8")


def load_launch_agent(path: Path) -> None:
    domain = f"gui/{os.getuid()}"
    subprocess.run(
        ["/bin/launchctl", "bootout", f"{domain}/{LAUNCH_AGENT_LABEL}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    result = subprocess.run(
        ["/bin/launchctl", "bootstrap", domain, str(path)],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise RuntimeError(f"cannot load Desktop watcher LaunchAgent: {detail}")


def load_hooks(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"description": "User-level Codex lifecycle hooks", "hooks": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"cannot parse existing {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"existing {path} must contain a JSON object")
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise RuntimeError(f"existing {path} has a non-object 'hooks' value")
    return data


def merge_hook(data: dict[str, Any], executable: Path) -> bool:
    command = f'"{executable}" hook'
    event_hooks = data["hooks"].setdefault("PermissionRequest", [])
    if not isinstance(event_hooks, list):
        raise RuntimeError("existing PermissionRequest hooks must be an array")
    for group in event_hooks:
        if not isinstance(group, dict):
            continue
        handlers = group.get("hooks", [])
        if isinstance(handlers, list):
            for handler in handlers:
                if isinstance(handler, dict) and handler.get("command") == command:
                    return False
    event_hooks.append(
        {
            "matcher": HOOK_MATCHER,
            "hooks": [
                {
                    "type": "command",
                    "command": command,
                    "timeout": 12,
                    "statusMessage": STATUS_MESSAGE,
                }
            ],
        }
    )
    return True


def main(argv: Optional[list[str]] = None) -> int:
    args = parser().parse_args(argv)
    source = Path(__file__).resolve().with_name("codex_approval_push.py")
    if not source.exists():
        raise RuntimeError(f"notifier source missing: {source}")
    executable = args.bin_dir.expanduser().resolve() / "codex-approval-push"
    hooks_path = args.codex_home.expanduser().resolve() / "hooks.json"
    launch_agent_path = (
        Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"
    )
    watcher_log_path = Path.home() / "Library" / "Logs" / f"{LAUNCH_AGENT_LABEL}.log"
    hooks = load_hooks(hooks_path)
    changed = merge_hook(hooks, executable)

    print(f"notifier: {source} -> {executable}")
    print(f"Codex hook: {hooks_path} ({'will update' if changed else 'already present'})")
    if not args.no_desktop_watcher:
        print(f"Desktop watcher: {launch_agent_path}")
    if args.dry_run:
        print(json.dumps(hooks, ensure_ascii=False, indent=2))
        if not args.no_desktop_watcher:
            print(launch_agent_plist(executable, watcher_log_path))
        return 0

    executable.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    shutil.copyfile(source, executable)
    executable.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    if changed:
        hooks_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if hooks_path.exists():
            backup = hooks_path.with_name(f"hooks.json.backup-{int(time.time())}")
            shutil.copy2(hooks_path, backup)
            print(f"backup: {backup}")
        temporary = hooks_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(hooks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.chmod(0o600)
        os.replace(temporary, hooks_path)
    if not args.no_desktop_watcher:
        launch_agent_path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        watcher_log_path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        temporary_plist = launch_agent_path.with_suffix(".plist.tmp")
        temporary_plist.write_text(
            launch_agent_plist(executable, watcher_log_path), encoding="utf-8"
        )
        temporary_plist.chmod(0o644)
        os.replace(temporary_plist, launch_agent_path)
        load_launch_agent(launch_agent_path)
    print("Installed. Run: codex-approval-push configure")
    print("Then restart Codex, open /hooks, and trust the new hook definition.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"install: {exc}", file=sys.stderr)
        raise SystemExit(1)
