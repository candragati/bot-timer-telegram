# bot-timer-telegram

> Telegram group-assistant bot for the `srabatsrobot` community — timers, prayer-time
> reminders, quotes, saved media, chat recording, reputation, ASL verification and
> moderation.

[![](https://img.shields.io/badge/Telegram-Account-blue.svg)](https://t.me/srabatsrobot)
![](https://img.shields.io/badge/Python-3.10%2B-green.svg)

The bot started life as `timer.py` from the python-telegram-bot examples and grew a
whole group-management feature set. It now lives in [`v3/`](v3/README.md) as a
**layered, fully asynchronous** package (`timerbot`) built on
**python-telegram-bot v22** (async `Application`, `JobQueue`), `aiosqlite` and
`httpx`.

* **Architecture & design notes:** [`v3/README.md`](v3/README.md)
* **Legacy history:** this branch (`refactor/solid-async-ptb`) replaces the original
  single-file `timerbot31.py` (PTB 12, threads, sync SQLite, `requests`); the
  `master` branch keeps the legacy implementation.

## Features

| Area | What it does |
| --- | --- |
| Timers | `/set` one-shot timers (duration, `HH:MM:SS`, `YYYY-MM-DD HH:MM:SS`), `/repeat` recurring timers, `/hitung` raw seconds, `/agenda` with timer ids, `/hapus` to cancel your own timers |
| Prayer times | `/set sholat <kota>` schedules today's reminders (imsak, terbit, dzuhur/jumat, ashar, maghrib, isya, plus a derived tahajud time) |
| Quotes | `/qotd` save/display, `/rqotd` random, `/dqotd` hide, `/sqotd` stats, `/xqotd` XLSX export |
| Saved media | `/smedia` store a replied media under a keyword, `/media` resend by keyword, `/rmedia` random, `/xmedia` download previews |
| Chat recording | `/baca` … `/tulis` captures messages (text, photos, stickers, forwards) into a PDF with avatars; `/judul` sets title/author |
| Profiles & reputation | `/setbio`, `/bio`, `/setme`, `/me`, `/afk` (+ auto AFK reply and welcome-back sticker), `/rg` / `/rb` reputation |
| New-member ASL | 10-minute ASL prompt with ban timer, age history validation, `/lupaUmur`, `/setUmur` |
| Moderation | Spam heuristics with auto-ban, NSFW filter (optional `nudenet`), English-day enforcement with warnings and 24 h mute |
| Group settings | `/setting en|asl|spam|nsfw <value>` (admins only) |
| Misc | `/berita` Google News RSS, `/cor` `/corstat` COVID stats + charts and subscriptions, `/status`, `/ping` process report (pm2 list style) + host metrics, `/help*`, admin `/log` (`-show` `-purge`) `/bash` `/eval` `/restart` `/restart_pull` |

## Quick start

```bash
git clone <repo> bot-timer-telegram
cd bot-timer-telegram/v3
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # pinned versions (python-telegram-bot 22.8, ...)
cp .env.example .env                     # then set TOKEN (and BOT_CHAT_ID / BOT_ID)
python3 timerbot31.py                    # or: python3 -m timerbot   (after `pip install -e .`)
```

* Python **3.10+** is required (3.10 and 3.13 are tested; see [Python version compatibility](#python-version-compatibility)).
* The SQLite database (`v3/database` by default) is created and migrated
  automatically on first start; an existing legacy database keeps working.
* `pip install -e .` in `v3/` makes `timerbot` importable; `python -m pytest` then
  runs the suite from `v3/`.

## Python version compatibility

| CPython | Status | Selected pins |
| --- | --- | --- |
| **3.10** | **tested** | matrix via markers: `Pillow==12.3.0`, `python-bidi==0.6.12`, `reportlab==5.1.0`, `pyflakes==4.0.3` (full 230-test suite passes on 3.10.22) |
| 3.11 | supported | `Pillow==13.0.0`, `python-bidi==0.7.0`, `reportlab==5.2.0`, `pyflakes==4.1.0` |
| 3.12 | supported | same as 3.11 |
| **3.13** | **verified** | full suite (tests, pyflakes, compileall) on Linux x86_64 |
| 3.14 | untested | may work; report failures |
| PyPy | untested | |

Dependency notes:
* `requirements.txt` and `pyproject.toml` carry `python_version` markers, so `pip install -r requirements.txt` resolves a working set on 3.10 and on 3.11+: `Pillow` (12.3.0 / 13.0.0), `python-bidi` (0.6.12 / 0.7.0), `reportlab` (5.1.0 / 5.2.0, because reportlab 5.2.0 requires `pillow>=13`), and dev-only `pyflakes` (4.0.3 / 4.1.0).
* `apscheduler==3.11.4` is pinned: PTB's `[job-queue]` extra allows `3.10.4`, which rejects `zoneinfo.ZoneInfo` with `TypeError: Only timezones from the pytz library are supported`. 3.11+ accepts `ZoneInfo`; `app.build_tzinfo()` additionally falls back to `pytz.timezone()` if an older APScheduler is already installed.
* `tzdata==2026.6` is pinned so `ZoneInfo("Asia/Jakarta")` resolves on Windows (there is no system tz database there).
* `python-dateutil==2.9.0.post0` (instead of 4.x) keeps 3.10 usable.
* The optional viewer (`pip install -e .[viewer]`) is only installable on **Python 3.13+** (`quart==0.23.1`); on 3.10–3.12 skip the viewer or use a compatible Quart version manually.
* `nudenet` and `pillow-heif` are optional and not pinned; their availability depends on your Python version/OS.

## Environment variables

See [`v3/.env.example`](v3/.env.example) for the annotated list.

| Variable | Default | Purpose |
| --- | --- | --- |
| `TOKEN` | — (**required**) | Telegram bot token (`BOT_TOKEN` also accepted) |
| `BOT_ID` | none | The bot's own user id (ignored when it joins a group) |
| `BOT_CHAT_ID` | none | Chat receiving backups and operational alerts |
| `SUDO_IDS` | legacy 3 admin ids | Comma-separated Telegram ids allowed to use `/eval` `/bash` `/log` `/restart` `/restart_pull` |
| `DB_PATH` | `v3/database` | SQLite database file |
| `LOG_DIR` | `v3/logs` | Rotating log directory |
| `TZ` | `Asia/Jakarta` | Timezone for daily jobs and messages |
| `GIT_BRANCH` | current branch | Branch pulled by `/restart_pull` |
| `RESTART_FILE` | `/tmp/bot_restart_info.json` | File `/restart_pull` writes before re-exec, read back on startup to report the restart |
| `DROP_PENDING_UPDATES` | `true` | `run_polling(drop_pending_updates=...)`: ignore updates queued while the bot was offline (no burst of old commands on start); set `false` to process the backlog |
| `BOT_API_URL` | none | Local Bot API server (e.g. `http://127.0.0.1:8082/`, `--local` mode) used **only as the large-file fallback**: updates/messages always go to `https://api.telegram.org`; uploads failing with "file is too big" (413) are replayed against this URL |
| `ENABLE_LEGACY_COMMANDS` | `false` | Register `/cm` `/cyt` `/usmedia` `/umedia` (and `/itungin` when API keys are set) |
| `ENABLE_CORONA_JOB` | `false` | Run the corona subscription poller (upstream KawalCorona API is dead; off by default) |
| `ENABLE_BACKUP_JOB` | `true` | Daily 18:00 backup upload |
| `PM2_PROCESS_NAME` | none | When set, `/restart` and `/restart_pull` call `pm2 restart <name>` instead of `os.execl` |
| `PM2_BIN` | `pm2` | PM2 executable path (set an absolute path when PATH is minimal) |
| `TIMER_DONE_RETENTION_DAYS` | `7` | Daily 03:00 sweep deletes `daftar_timer` rows with `done = 1` older than N days; `0` disables it |
| `MESSAGE_COOLDOWN_SECONDS` | `3` | Per-user, per-command message gate: only the first message from a user for a command inside N seconds is served; the rest of a burst of that command is dropped, and a message that passes the cooldown while that user's earlier update for the same command is still running is queued (FIFO, max 5 pending per user+command) and processed after it finishes. Different commands have independent cooldown and queue; non-command messages share one per-user bucket. `0` disables the cooldown |
| `GITHUB_WEBHOOK_SECRET` | none | HMAC secret for the GitHub push webhook (enables the receiver together with the port below) |
| `GITHUB_WEBHOOK_PORT` | none | Port the bot listens on for `POST /api/git_webhook` |
| `GITHUB_NOTIFY_CHAT_ID` | `BOT_CHAT_ID` | Chat that receives GitHub push notifications |
| `API_SOCMED` | none | Base URL of the socmed downloader Worker used by `/cm` (e.g. `https://streamer-socmed.ymahessa.workers.dev`) |
| `API_SOCMED_TOKEN` | none | Token sent as `x-api-token` to the socmed Worker (needed for `/api/tiktok`, `/api/ig`, …) |
| `ICETEA`, `QKEY`, `MATHPIX_APP_ID`, `MATHPIX_APP_KEY`, `WOLFRAM_APP_ID`, `MEDIA_TARGET_CHAT_ID` | none | Optional integrations |

## Command reference

42 commands are registered by default: the 38 legacy-parity commands plus `/repeat`, `/hapus`,
`/restart` and `/status`, `/ping`. With the 8 `/ex_*` demos that is 50 command handlers; group 0 holds 52
handlers in total (plus the callback-query router and the new-members message handler).

### Timers

| Command | Description |
| --- | --- |
| `/set <durasi> <pesan>` | One-shot timer. Duration: bare seconds (`5`), `5s`, `5d`, `5m`, `5h`, `5j` |
| `/set HH:MM:SS <pesan>` | One-shot timer today at that clock time |
| `/set YYYY-MM-DD HH:MM:SS <pesan>` | One-shot timer at an exact date/time |
| `/set sholat <kota>` | Schedule today's prayer reminders for a city (see [city list](https://api.banghasan.com/sholat/format/json/kota)) |
| `/repeat <durasi\|HH:MM:SS> <pesan>` | **Recurring timer**: fires every interval until `/hapus <id>`. Minimum 5 s, max 10 active repeats per user per chat |
| `/hitung <detik> <pesan>` | Timer given raw seconds |
| `/agenda` | List your pending timers: `#id`, due time, message, `[ulang tiap <interval>]` for repeats, overdue marker |
| `/hapus <id>` | Delete your own timer by id (pending, done or repeating) |
| `/hapus all` | Show how many timers you have; add `ya` (`/hapus all ya`) to delete them all |
| `/start` | Greeting / usage hint |

Examples:

```
/set 5 oke                     → bot writes 'oke' after 5 seconds
/set 5m oke                    → 5 minutes
/set 2h oke                    → 2 hours
/set 13:00:00 sholat           → today at 13:00:00
/set 2018-12-11 01:02:03 oke   → that date and time
/set sholat jakarta            → prayer reminders for Jakarta
/repeat 5m minum obat          → repeats every 5 minutes until /hapus <id>
/repeat 00:30:00 laporan       → repeats every 30 minutes (HH:MM:SS interval)
/agenda                        → #12 2026-12-31 10:05:00 minum obat [ulang tiap 5m]
/hapus 12                      → stops the repeating timer
/hapus all ya                  → deletes every timer you own in this chat
```

Ownership is enforced in SQL: `/hapus <id>` only deletes rows whose `chat_id` and
`user_id` both match the caller, so ids cannot be used to touch other members'
timers. `/agenda` shows ids so members can copy the id they want to remove.

### Other commands

| Group | Commands |
| --- | --- |
| Help | `/help`, `/help_timer`, `/help_jadwal_sholat`, `/help_qotd` |
| Quotes | `/qotd` (reply to save, or `/qotd <id>`), `/rqotd`, `/dqotd <id>`, `/sqotd [member\|@username]`, `/xqotd` |
| Media | `/smedia <keyword>` (reply), `/media <keyword>`, `/rmedia`, `/xmedia` |
| Recording | `/baca`, `/tulis`, `/judul` (reply) |
| Profiles | `/setbio <teks>` (reply), `/bio` (reply), `/setme <teks>`, `/me`, `/afk <alasan>` |
| Reputation | `/rg <alasan>` (reply), `/rb <alasan>` (reply) |
| Settings | `/setting en <Sen..Sun\|clear>`, `/setting asl\|spam\|nsfw ON\|OFF[\|UMUR]` |
| ASL | `/lupaUmur`, `/setUmur <umur>` |
| Misc | `/berita [id\|en] [kata kunci]`, `/cor <provinsi\|sub\|unsub>`, `/corstat <provinsi>`, `/status`, `/ping`, `/spam` (reply) |
| Admin (SUDO) | `/allow_chat [chatid,chatid...]` (toggle whitelist for /cm & /cyt; no args = list), `/log [name]`, `/log -cut N [name]`, `/log -show` (rich file list + sizes), `/log -purge`, `/log -trun [name]`, `/bash <cmd>` (live rich edit, throttled), `/eval <python>`, `/restart`, `/restart_pull` |
| Legacy (opt-in; sudo anywhere, other users only in whitelisted chats, which also auto-download plain links without /cm or /cyt) | `/cm <link>` or `/cm` as a reply to a message containing the link (Instagram/TikTok/Facebook/X/Reddit via the socmed Worker; sends `⏳ processing…`, edits it on error, deletes it after the media), `/cyt` (video card + format buttons; `/cyt <url> --video 1080`, `/cyt <url> --audio [mp3|aac|flac|wav|opus|ogg]` (default opus); downloads stop only after 900 s without progress (`CYT_TIMEOUT` overrides; active downloads keep going), `/usmedia`, `/umedia`, `/itungin` |

Automatic behaviour (message handler groups, unchanged from master): a per-user,
per-command message gate on `QueueApplication.process_update` (not a handler
group) serves only the first message of a burst of the same command, drops the
rest, and queues a message that passes the cooldown while the user's earlier
update for that command is still running (FIFO, max 5 pending per user+command)
so it runs after that work finishes. Different commands have independent
cooldown and queue; non-command messages share one per-user bucket. Then new
members get the ASL prompt (group 0), mentions/replies to AFK members are
answered (group 1), non-English messages on the English day are warned/muted
(group 2), messages are recorded while `/baca` is active (group 3), any message
clears AFK (group 4), ASL answers are parsed (group 5), spam is auto-banned when
`setting spam ON` (group 7), NSFW media is deleted when `setting nsfw ON` (group 8).

## Architecture

```
bot-timer-telegram/
├── README.md                       this file
└── v3/
    ├── pyproject.toml              project 'timerbot' (src layout, pytest config)
    ├── README.md                   detailed architecture / SOLID / async / DB notes
    ├── requirements.txt            pip requirements (mirrors pyproject dependencies)
    ├── .env.example                annotated environment template
    ├── timerbot31.py               thin entry → timerbot.app.main()
    ├── config.py                   legacy Config shim (no Updater at import)
    ├── templates/participants.html media-viewer template (scripts/web_viewer.py)
    ├── gambar/                     text assets (legacy avatars/previews folder)
    ├── scripts/
    │   ├── backup.py               asyncio supervisor (restart loop)
    │   ├── kandang_sarbot.py       process monitor + git pull + 18:00 backup
    │   ├── web_viewer.py          optional async Quart (ASGI) media viewer
    │   ├── flask_web.py           compat alias → web_viewer.py
    │   └── check_safety_code.py    standalone AST safety checker
    ├── src/timerbot/
    │   ├── app.py                  composition root (build_application / main)
    │   ├── __main__.py             python -m timerbot
    │   ├── config.py               Settings dataclass + load_settings()
    │   ├── logging_setup.py        rotating file + console logging
    │   ├── domain/                 pure logic, zero I/O
    │   │   ├── models.py           Timer, AgendaEntry, MediaDescriptor, ...
    │   │   ├── ports.py            Protocol interfaces (repos, integrations, Messenger)
    │   │   ├── errors.py           DomainError hierarchy
    │   │   ├── timeparse.py        /set durations, clock/datetime, /repeat intervals
    │   │   ├── spam.py, escaping.py, safety.py, text.py, asl.py
    │   │   └── kamus.py            id/en message catalogue
    │   ├── application/            use-case services (depend only on ports)
    │   │   ├── timers.py           TimerService, TimerDeliveryService
    │   │   ├── prayer.py, quotes.py, media.py, recording.py, reputation.py
    │   │   ├── profiles.py, settings.py, membership.py, english_day.py
    │   │   ├── moderation.py, corona.py, news.py, admin.py
    │   └── infrastructure/
    │       ├── database.py         aiosqlite wrapper + schema + migrations
    │       ├── repositories/       SQLite implementations of the repo ports
    │       ├── integrations/       sholat, corona, langdetect, nsfw, pdf, slideshow,
    │       │                       backup, social, news, icetea
    │       └── telegram/
    │           ├── runtime.py      typed DI container (Integrations/Services/Runtime)
    │           ├── messenger.py    MessengerPort adapter over Bot
    │           ├── jobs.py         timer-poll, timer-purge, corona-poll, daily-backup
    │           ├── compat.py       forward_origin helpers
    │           ├── cooldown.py     per-user, per-command gate: cooldown + FIFO queue (QueueApplication)
    │           └── handlers/       thin presentation layer (17 modules)
    └── tests/                      unittest suite (offline, 627 tests)
```

Dependency rule: `domain` ← `application` ← `infrastructure` ← `app`. Handlers
never import repositories or SQL; they call application services through the
runtime container and render the result.

## Development & testing

```bash
cd v3
python -m unittest discover -s tests -t . -v   # stdlib unittest (627 tests, offline)
python -m compileall -q src scripts            # syntax check
python -m pyflakes src scripts tests           # lint
# with dev extras (pip install -e ".[dev]"):
python -m pytest -q
```

Tests never touch the network or a real bot token: they cover time/interval
parsing, spam/safety/AST helpers, kamus completeness, the SQLite schema and
migrations (including a legacy DB without `repeat_seconds`), every repository,
the timer use cases (schedule, repeat guards/limits, ownership-enforced cancel,
agenda, reschedule), fake-bot delivery, handler-level `/set` `/repeat` `/agenda`
`/hapus` flows, and an offline `build_application` with exact command, handler
group and job assertions.

## Legacy migration notes

* **Layout:** `v3/bot/*` moved to `v3/src/timerbot/{domain,application,infrastructure}`
  and the standalone scripts to `v3/scripts/`. Entry points (`v3/timerbot31.py`,
  `v3/config.py`) keep working; `v3/app.py` is now `v3/scripts/web_viewer.py`
  (async Quart viewer; `flask_web.py` kept as alias),
  `v3/backup.py` → `v3/scripts/backup.py`, `v3/kandang_sarbot.py` →
  `v3/scripts/kandang_sarbot.py`.
* **Database:** same tables and column names; one additive migration
  (`daftar_timer.repeat_seconds INTEGER DEFAULT 0`) is applied automatically on
  connect via `PRAGMA table_info` + `ALTER TABLE`, so old database files keep
  working untouched.
* **Behaviour:** intentional bug fixes from the refactor are listed in
  [`v3/README.md`](v3/README.md#deliberate-behaviour-fixes-vs-master).
* **Legacy commands** (`/cm`, `/cyt` via yt-dlp, `/usmedia`, `/umedia`, `/itungin`) stay opt-in
  via `ENABLE_LEGACY_COMMANDS=true`.
* **HTTP:** one shared `httpx.AsyncClient` is created at startup and injected into every
  integration; TLS verification is disabled process-wide (`verify=False`, Bot API included).

## TODO

- [x] jadwal sholat
- [x] penambahan timer dengan format jam
- [x] penambahan timer dengan format tanggal
- [x] pembuatan database
- [x] hapus timer — `/hapus <id>` and `/hapus all` (confirm with `/hapus all ya`); ids shown in `/agenda`; ownership enforced by chat + user; works for pending, done and repeating rows
- [x] repeated timer — `/repeat <durasi|HH:MM:SS> <pesan>`; fires and reschedules itself; interval stored in `daftar_timer.repeat_seconds` (auto-migrated); min 5 s, max 10 active repeats per user per chat; `/hapus <id>` stops it; `/agenda` marks repeats with `[ulang tiap …]`

## Requirements and installation

### Python packages

```bash
cd v3
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

Pinned: `python-telegram-bot[job-queue]==22.8`, `apscheduler==3.11.4`,
`python-dotenv`, `aiosqlite`, `httpx`, `feedparser`, `openpyxl`, `reportlab`,
`python-bidi`, `arabic-reshaper`, `emoji`, `Pillow`, `python-dateutil`
(python_version markers keep Python 3.10 usable). Optional extras:
`.[viewer]` (quart, Python 3.13+), `.[nsfw]` (nudenet), `.[heic]`
(pillow-heif), `.[youtube]` (yt-dlp). Full list: `v3/requirements.txt`.

### System tools

| Tool | Needed for | Install / fallback |
| --- | --- | --- |
| **ffmpeg** | merge video+audio, mp3/flac extraction, thumbnails | auto-downloaded to `v3/storage/ffmpeg`; manual: `sudo apt-get install -y ffmpeg` |
| **yt-dlp** | `/cyt` YouTube download | `pip install yt-dlp` (needs Python ≥ 3.11); else `/cyt` fetches the standalone `yt-dlp_linux` into `v3/storage/yt-dlp` |
| **deno** or **node ≥ 22** | YouTube JS challenge | auto-downloaded to `v3/storage/deno`; override `YTDLP_JS_RUNTIME=deno:/path` |
| **SQLite** | `v3/database` | built into Python, nothing to install |
| **telegram-bot-api** (optional) | >50 MB uploads via local Bot API (`BOT_API_URL`) | official binary, run with `--local --http-port=8082` |

`/cyt` bootstraps ffmpeg, yt-dlp and deno on first use (one download each,
smoke-tested, stored under `settings.base_dir/storage/`, git-ignored). If the
server cannot reach GitHub, install ffmpeg/yt-dlp through the package manager
instead. See `v3/README.md#requirements-and-installation` for the full commands.

## Change log

- 2026-12 (refactor/solid-async-ptb): layered `src/timerbot` package (domain /
  application / infrastructure), fully async I/O, `/hapus` + `/repeat` timer
  commands, DB migration for `repeat_seconds`, rewritten READMEs, 86 offline tests.
- 22-12-2018 : tambahan waktu sholat tahajud
- 30-11-2018 : hari jum'at, sholat dzuhur berubah menjadi sholat jumat
- 25-11-2018 : khusus hari minggu, bot akan menggunakan bahasa inggris (mengikuti rules pada group @KodingTeh)
- 18-11-2018 : random footnote untuk jadwal sholat
- 19-11-2018 : tambah fitur jadwal sholat
- 15-11-2018 : tambah fitur agenda
- 13-11-2018 : timerbot versi 3 mulai menggunakan database sqlite
- 02-11-2018 : fix bug markdown. thanks @MuhShalah007
