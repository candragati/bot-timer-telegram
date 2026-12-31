# GitHub push → Telegram notifier (Cloudflare Worker)

Receives a GitHub `push` webhook and forwards it to Telegram through the bot,
using the same message format as the bot's built-in receiver
(`timerbot/domain/github_webhook.py`).

## Bindings (environment, never committed)

| Name | Kind | Purpose |
| :--- | :--- | :--- |
| `GITHUB_WEBHOOK_SECRET` | secret | HMAC secret configured on the GitHub webhook |
| `TELEGRAM_BOT_TOKEN` | secret | token of the bot that sends the notification |
| `TELEGRAM_CHAT_ID` | secret | chat/user id that receives the notification |

## Deploy

`deploy.py` reads the Cloudflare credentials from `CF_API_TOKEN`/`CF_ACCOUNT_ID`
(or the cf-account-skill's `references/active.json`) and the three bindings from
the environment:

```bash
export GITHUB_WEBHOOK_SECRET="$(cat .webhook-secret)"
export TELEGRAM_BOT_TOKEN="<bot token>"
export TELEGRAM_CHAT_ID="<chat id>"
python3 deploy.py            # uploads worker.js as an ES module with the bindings
python3 deploy.py --show     # prints the workers.dev URL
```

`wrangler.toml` is provided for `npx wrangler deploy` users; set the secrets with
`npx wrangler secret put <NAME>`.

## Endpoint

`POST https://github-webhook-notifier.<subdomain>.workers.dev/`

- Missing GitHub headers / non-GitHub User-Agent / bad `X-Hub-Signature-256` → `400`.
- `ping` → `200 pong`; any event other than `push` → `200 ignored event: <name>`.
- `push` → formats the commits and posts them to Telegram (`200 success`).

Configure it in the repo: Settings → Webhooks → Add webhook, payload URL above,
content type `application/json`, the same secret as `GITHUB_WEBHOOK_SECRET`.

<!-- webhook test 20261231T122348Z -->

<!-- webhook test 2 20261231T122620Z -->

## Cron fallback (optional)

The GitHub webhook is the primary path. If a repo webhook cannot be configured,
set `GITHUB_POLL_CRON` (e.g. `* * * * *`, Cloudflare's minimum granularity is
one minute) when running `deploy.py`: the Worker then also polls the public
Atom commit feed (`GITHUB_REPOS`, `GITHUB_BRANCH`) every minute and notifies new
commits. Without `GITHUB_POLL_CRON` no schedule is installed (webhook-only).
`GET /api/poll?secret=...` runs one poll manually and
`GET /api/status?secret=...` shows the last webhook delivery and polled head.
