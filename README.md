# Codex Approval Push Notification for iPad

Codexが承認を要求する直前の`PermissionRequest` hookを受け取り、プロジェクト名・Mac名・tool・理由をPushover経由で指定iPadへ送ります。macOSの通知や通知音には依存しません。複数のMacに同じhookを導入すると、1台のiPadを共通の承認要求通知端末として使えます。

```text
Mac mini ── Codex ──┐
                    │
MacBook ─── Codex ──┼─→ PermissionRequest hook
                    │              ↓
その他Mac ─ Codex ──┘       codex-approval-push
                                   ↓ HTTPS
                             Pushover / APNs
                                   ↓
                                  iPad
```

通知本文はコマンドそのものを含めません。API key、token、パスワードなどがコマンドに入っていてもPush本文へ流出させず、次の情報だけを表示します。

```text
🔐 Codex approval required

Project: Honzon
Host: Kentos-Mac-mini
Tool: Bash
Reason: command requires permission
```

## backendの選定

Pushoverを採用しています。

- iPhone/iPadクライアントはApple Push Notification service（APNs）で即時通知を受信する。
- APIの`device` parameterで、同じアカウントの中でもiPadを個別指定できる。
- HTTP APIだけで動き、各Macに常駐daemonやmacOS通知設定を必要としない。
- Python標準libraryだけで送れるため、Macごとの依存環境が増えない。

公式資料:

- [Pushover device clients](https://pushover.net/clients)
- [Pushover Message API](https://pushover.net/api)
- [Codex Hooks](https://learn.chatgpt.com/codex/hooks)

### iPhoneにも通知される可能性について

Pushoverは、`device`を省略した場合は同一アカウントの全active deviceへ送ります。また、指定したdevice名が存在しない・rename済み・disabledの場合にも、通知を失わないため全active deviceへfallbackします。そのため同じPushoverアカウントをiPhoneでも使っている場合、誤設定時にiPhoneへ届く可能性があります。

この実装は各通知の直前にPushoverのUser/Group Validation APIで指定iPadがactiveであることを検証し、検証失敗時はmessage APIを呼ばずに終了します。これにより、typoやrenameによる通常の全端末fallbackを防ぎます。ただし検証と送信は別requestなので、その極めて短い間にdevice状態が変わるraceをAPI上完全には排除できません。

iPadだけへの配信を最も確実にするには、次の構成を推奨します。

1. Codex通知専用のPushoverアカウントを作る。
2. そのアカウントには対象iPadだけを登録する。
3. iPhoneにはその専用アカウントでloginしない。

同一アカウントをiPadとiPhoneで共用する場合でも、正常なdevice指定時はiPadだけへ送ります。

## iPadOS側の設定

1. iPadのApp StoreからPushoverをinstallする。
2. Pushoverへloginし、対象iPadを一意なdevice名（例: `codex-ipad`）で登録する。
3. iPadOSの「設定」→「通知」→「Pushover」で「通知を許可」をONにする。
4. Lock Screen、Notification Center、Bannerを有効にし、Soundも有効にする。
5. 集中modeを使う場合は、その集中modeの「通知を許可するApp」にPushoverを追加する。追加しない場合、Pushは到達しても表示や音が遅れることがある。
6. Pushover dashboardで対象deviceがEnabledかつOnlineであることを確認する。
7. [Pushover dashboard](https://pushover.net/)でApplication/API Tokenを作り、User Key、Application API Token、iPadのdevice名を控える。

Push受信にはiPadのWi-Fiまたはcellular data接続が必要です。iPadOSの通知要約を使っている場合は、Pushoverを要約対象から外すことも推奨します。

## 各Macへの導入

この手順をCodexを使うすべてのMacで行います。installerは既存の`~/.codex/hooks.json`を読み、既存hookを残したまま`PermissionRequest` hookを追加します。更新前にtimestamp付きbackupも作成します。

まず変更予定を確認します。

```bash
cd /path/to/codex-push-notification
python3 install.py --dry-run
```

内容に問題がなければinstallします。

```bash
python3 install.py
```

標準のinstall先は次の通りです。

- executable: `~/.local/bin/codex-approval-push`
- Codex hook: `${CODEX_HOME:-~/.codex}/hooks.json`
- secret config: `~/.config/codex-approval-push/config.json`

`~/.local/bin`が`PATH`に入っていなくても、hookはabsolute pathで呼ぶため動作します。

次にtokenを対話入力します。tokenとUser Keyは画面にechoされず、configはpermission `0600`で保存されます。

```bash
~/.local/bin/codex-approval-push configure
```

Macを識別できるHost labelをMacごとに設定してください。Projectはhook payloadの`cwd` basenameを使います。任意の表示名に変えたい場合はconfigの`project_aliases`へabsolute pathを追加します。

```json
{
  "project_aliases": {
    "/Users/kent/dev/Honzon": "Honzon"
  }
}
```

環境変数による上書きもできます。

- `PUSHOVER_APP_TOKEN`
- `PUSHOVER_USER_KEY`
- `PUSHOVER_DEVICE`
- `CODEX_APPROVAL_HOST_LABEL`
- `CODEX_APPROVAL_PUSH_CONFIG`（config pathの変更）

Codexをrestartし、CLIの`/hooks`で新しいhook定義をreviewしてtrustします。Codexは変更された非managed hookを、その定義hashが信頼されるまでskipします。すべてのprojectに適用するため、hookはproject-localではなくuser-levelにinstallします。

## 検証

### 1. local test

```bash
make check
python3 install.py --dry-run
```

### 2. iPad target validation

Pushを送らず、token・User Key・iPad device名の組み合わせを検証します。

```bash
~/.local/bin/codex-approval-push validate
```

### 3. iPad test notification

```bash
~/.local/bin/codex-approval-push test
```

CLIに`accepted`と出るのはPushover APIがrequestを受理したことだけを示します。**iPadのLock Screen、Banner、またはNotification Centerに通知が実際に表示された時点で成功**です。iPhoneへの到達を成功判定には使いません。

### 4. 実payloadに近いrender test

network送信せず通知内容を確認します。

```bash
CODEX_APPROVAL_PUSH_CONFIG=./config.example.json \
  python3 codex_approval_push.py render < examples/permission-request.json
```

`config.example.json`のplaceholder tokenはrenderではnetworkへ送信されません。

### 5. Codex PermissionRequest end-to-end test

各Macで以下を行います。

1. Codexを起動し、`/hooks`でhookがEnabled/Trustedになっていることを確認する。
2. 現在のsandbox外へのwriteなど、Codexが実際に承認dialogを出す安全なtest操作を依頼する。
3. 承認dialogが出る直前に、iPadへ`Project`、`Host`、`Tool`、`Reason`を含む通知が届くことを確認する。
4. iPad通知のHostがtest中のMac、Projectがtest中のprojectと一致することを確認する。
5. Mac mini、MacBook、その他すべてのCodex実行Macで繰り返す。

最終success conditionは、対象となる**すべてのMacの実際の`PermissionRequest`から、同じiPadへの通知到達を目視確認できること**です。このrepository単体のunit testやAPI受理だけではend-to-end完了とは判定しません。

## 運用とtroubleshooting

- 承認処理自体は変更しません。hookはallow/deny JSONをstdoutへ返さないため、承認は従来どおりCodex UIで行います。
- 通知失敗時、hookはnon-zeroで終了しCodex側にhook failureを表示しますが、通常の承認dialogは継続します。
- `target device ... is not active; refusing to send`の場合は、Pushover dashboardのdevice名、Enabled状態、configの`pushover_device`を照合します。このfail-closed動作はiPhoneなどへのfallback防止です。
- Pushover API tokenとUser Keyをrepositoryへcommitしないでください。標準config pathはrepository外です。
- command本文はPushへ含めません。ReasonはCodex payloadにhuman-readable descriptionがある場合だけそれを使い、なければtool別の一般文言を使います。
- 通知はdefaultでPushover priority `1`です。繰り返し警報とacknowledgementを要求するemergency priority `2`にはしていません。

## 開発

Python 3.9以降、外部packageなしで動作します。

```bash
make test
make check
```
