# codex-notify

[日本語](README.ja.md)

`codex-notify` plays distinct local macOS sounds when Codex requests approval
and when a turn finishes. It is a small, dependency-free Python command with a
Homebrew service for Codex Desktop support.

```text
Codex CLI ───── PermissionRequest / Stop hooks ─┐
                                                ├─→ codex-notify → afplay → Mac speakers
Codex Desktop ─ local session event watcher ────┘
```

No push service, account, API key, internet connection, Notification Center,
or external server is required. The tool never approves a request; it only
plays a sound.

## Install

```bash
brew install KentoYana/tap/codex-notify
codex-notify install
brew services start codex-notify
```

Restart Codex after installing. In Codex CLI, open `/hooks`, review the two
user-level hooks, and trust them. `brew services` supplies the Desktop fallback;
CLI-only users may omit it.

Verify the setup:

```bash
codex-notify test approval
codex-notify test completion
codex-notify doctor
```

## What triggers a sound

| Event | Default sound | Source |
| --- | --- | --- |
| Approval required | Funk, twice | `PermissionRequest` hook; Desktop watcher fallback |
| Codex turn finished | Hero, once | `Stop` hook; Desktop watcher fallback |

“Finished” means that one Codex turn ended. It does not claim that a whole
project, issue, or multi-turn objective is complete.

The Desktop fallback incrementally reads new records in `~/.codex/sessions` and
ignores existing history. It handles only sessions whose originator is
`Codex Desktop`, so CLI completion sounds are not duplicated. It sends no data
off the Mac and does not copy commands into logs.

## Choose sounds

List built-in sounds:

```bash
codex-notify sounds
```

Create `~/.config/codex-notify/config.json` to change defaults or disable an
event:

```json
{
  "approval_sound": "Funk",
  "approval_repeats": 2,
  "approval_volume": 1.0,
  "completion_sound": "Hero",
  "completion_repeats": 1,
  "completion_volume": 1.0,
  "notify_approval": true,
  "notify_completion": true
}
```

A sound may be a built-in name or an absolute path to an audio file. Environment
variables `CODEX_NOTIFY_APPROVAL_SOUND`, `CODEX_NOTIFY_COMPLETION_SOUND`, and
`CODEX_NOTIFY_CONFIG` can override these values. Repeat counts may be 1–5 and
playback volume may be 0.0–1.0. Playback volume does not alter the Mac's global
output volume.

## Commands

```text
codex-notify install                 merge user-level lifecycle hooks
codex-notify uninstall               remove only this tool's hooks
codex-notify test approval           play the approval sound
codex-notify test completion         play the completion sound
codex-notify watch                   watch Codex Desktop events
codex-notify doctor                  check sounds and hooks
codex-notify sounds                  list built-in macOS sounds
```

The installer preserves unrelated entries in `~/.codex/hooks.json`, removes
legacy `codex-approval-push` entries, and creates a timestamped backup before
writing. To uninstall fully:

```bash
brew services stop codex-notify
codex-notify uninstall
brew uninstall codex-notify
```

## Troubleshooting

- Check the Mac output device and volume. `codex-notify` follows the current
  macOS audio output and does not override the output volume or mute state.
- Run `codex-notify doctor` after changing hooks or sound files.
- Restart Codex and re-trust changed hooks in CLI with `/hooks`.
- Inspect the service with `brew services list` and
  `tail -n 30 "$(brew --prefix)/var/log/codex-notify.log"`.
- The Desktop watcher is a compatibility fallback based on Codex's local
  session record format. A Codex update may require a matching update here.

## Development

Requires macOS and Python 3.9 or newer. Runtime dependencies: none.

```bash
make check
python3 codex_notify.py install --dry-run
```

This community project is not affiliated with or endorsed by OpenAI. Codex hook
behavior is documented in the [official Codex Hooks documentation](https://learn.chatgpt.com/docs/hooks).

MIT licensed.
