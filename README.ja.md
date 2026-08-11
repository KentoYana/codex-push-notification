# codex-notify

[English](README.md)

`codex-notify`は、Codexが承認を必要としたときと、1 turnを終えたときに、
Macから異なる音を鳴らす小さなツールです。外部Python packageは使わず、
Codex Desktop対応の常駐処理もHomebrew serviceで管理します。

```text
Codex CLI ───── PermissionRequest / Stop hooks ─┐
                                                ├─→ codex-notify → afplay → Macの音声出力
Codex Desktop ─ local session event watcher ────┘
```

Pushサービス、アカウント、API key、インターネット接続、macOS通知センターは
不要です。承認操作を自動化するものではなく、音を鳴らすだけです。

## インストール

```bash
brew install KentoYana/tap/codex-notify
codex-notify install
brew services start codex-notify
```

インストール後にCodexを再起動してください。Codex CLIでは`/hooks`を開き、
追加された2つのuser-level hookを確認してtrustします。`brew services`はDesktop版
の補完用なので、CLIしか使わないMacでは省略できます。

動作確認:

```bash
codex-notify test approval
codex-notify test completion
codex-notify doctor
```

## 音が鳴るタイミング

| Event | Default音 | 検出元 |
| --- | --- | --- |
| 承認が必要 | Funkを2回 | `PermissionRequest` hook、Desktop watcher |
| Codexのturn終了 | Heroを1回 | `Stop` hook、Desktop watcher |

ここで「完了」は、Codexの1 turnが終了したという意味です。プロジェクト全体や
複数turnにまたがる目的が完了したという意味ではありません。

Desktop watcherは`~/.codex/sessions`への新しい追記だけを読み、過去の履歴は
再生しません。`Codex Desktop`由来のsessionだけを対象にするため、CLIの
完了音と二重になりません。Mac外へデータを送らず、command本文もlogへ
コピーしません。

## 音の変更

macOS内蔵音を一覧表示できます。

```bash
codex-notify sounds
```

`~/.config/codex-notify/config.json`を作ると、音の変更やeventごとの無効化が
できます。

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

音はmacOS内蔵音の名前、または音声fileのabsolute pathで指定します。
`CODEX_NOTIFY_APPROVAL_SOUND`、`CODEX_NOTIFY_COMPLETION_SOUND`、
`CODEX_NOTIFY_CONFIG`でも上書きできます。繰り返し回数は1〜5、再生音量は
0.0〜1.0で指定します。この音量設定はMac全体の出力音量を変更しません。

## 主なcommand

```text
codex-notify install                 user-level lifecycle hookを追加
codex-notify uninstall               このツールのhookだけを削除
codex-notify test approval           承認音を試す
codex-notify test completion         完了音を試す
codex-notify watch                   Codex Desktop eventを監視
codex-notify doctor                  音とhookの設定を診断
codex-notify sounds                  macOS内蔵音を一覧表示
```

installerは`~/.codex/hooks.json`内の無関係なhookを保持し、旧
`codex-approval-push` entryを置き換え、書き込み前にtimestamp付きbackupを
作成します。完全に削除する場合:

```bash
brew services stop codex-notify
codex-notify uninstall
brew uninstall codex-notify
```

## トラブルシューティング

- Macの音量と出力先を確認してください。現在のmacOS音声出力に従い、muteを
  強制解除しません。
- hookや音声fileを変更した後は`codex-notify doctor`を実行してください。
- Codexを再起動し、CLIの`/hooks`で変更後のhookを再度trustしてください。
- `brew services list`と
  `tail -n 30 "$(brew --prefix)/var/log/codex-notify.log"`でserviceを確認できます。
- Desktop watcherはCodexのlocal session record形式を利用する互換処理です。
  Codex側の形式変更時には本ツールの更新が必要になる場合があります。

## 開発

macOSとPython 3.9以降が必要です。runtimeの外部依存はありません。

```bash
make check
python3 codex_notify.py install --dry-run
```

OpenAIとは独立したcommunity projectです。Codex hookの仕様は
[Codex Hooks公式ドキュメント](https://learn.chatgpt.com/docs/hooks)を参照してください。

MIT Licenseです。
