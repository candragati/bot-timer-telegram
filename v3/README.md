# bot-timer-telegram v3 — async refactor

Telegram group-assistant bot for the `srabatsrobot` community: timers, prayer
time reminders, agenda, quote-of-the-day, saved media, chat recording to PDF,
reputation, ASL/age verification for new members, spam/NSFW filtering, English
day enforcement, and admin utilities.

This branch (`refactor/solid-async-ptb`) rewrites the original single-file
`timerbot31.py` (python-telegram-bot 12, threading, sync SQLite, `requests`)
as a modular, fully asynchronous application on **python-telegram-bot v22.8**
(async `Application` API, `JobQueue`, `httpx`, `aiosqlite`).

## Quick start

```bash
cd v3
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # includes python-telegram-bot[job-queue]>=22
cp .env.example .env                     # then set TOKEN (and BOT_CHAT_ID / BOT_ID)
python3 timerbot31.py                    # or: python3 -m v3.timerbot31 (from repo root)
```

The SQLite file `v3/database` is created automatically from `bot/db.py` DDL if it
does not exist (`CREATE TABLE IF NOT EXISTS`), and an existing legacy database
keeps working unchanged (same table and column names).

`.gitignore` ignores a top-level `config.py`; the refactor keeps the old
`v3/config.py` path as a compatibility shim and adds a negation rule for
`v3/bot/config.py`.

## Entry points

| File | Purpose |
| --- | --- |
| `v3/timerbot31.py` | Thin entry point → `bot.main.main()` (long polling) |
| `v3/app.py` | Optional standalone Flask media viewer (`/` renders `templates/participants.html`, DB opened read-only) |
| `v3/backup.py` | Async supervisor: runs `timerbot31.py` and restarts it when it exits |
| `v3/kandang_sarbot.py` | Async process monitor (`git pull` + run + restart + Telegram alerts) and daily 18:00 backup upload |
| `v3/check_safety_code.py` | Compatibility shim → `bot.utils.safety.check_code_safety` (AST safety check used by `/restart_pull`) |

## Why the old code could not simply be updated

* `python-telegram-bot` 12.8 is incompatible with v20+ (no `Updater(use_context=)`,
  `Filters.`, `pass_args`, `CallbackContext`, sync `bot.*` calls, `Message.to_dict()`
  based updates, `Message.forward_from`, `Sticker.thumb`, `kick_chat_member`).
* A `threading.Thread` polled `daftar_timer` every second and built `Bot()` per
  call; a global `Config.updater` was created at import time.
* Every handler was a method on one 1814-line `bot_timer` god-class; SQL was
  interpolated with `%` formatting (SQL injection / quoting bugs); several paths
  crashed on missing rows (`bar[0][0]` without checking `jum`).
* `requests` + `googletrans` + `feedparser.parse(url)` blocked the event loop.

## Architecture

```
v3/
├── timerbot31.py                 entry point
├── config.py                     legacy Config shim (no Updater at import)
├── app.py                        optional Flask viewer
├── backup.py                     async supervisor
├── kandang_sarbot.py             process monitor + scheduled backup
├── check_safety_code.py          safety-checker shim
├── requirements.txt
├── .env.example
├── README.md
├── templates/participants.html   Flask template used by app.py
├── bot/
│   ├── main.py                   build_application(), post_init/post_shutdown, main()
│   ├── config.py                 Settings dataclass + load_settings() (dotenv)
│   ├── runtime.py                Runtime container (settings, repos, services) in bot_data
│   ├── db.py                     aiosqlite Database + schema DDL
│   ├── jobs.py                   JobQueue: timer-poll (1s), corona-poll (5m), daily-backup (18:00)
│   ├── kamus.py                  message catalogue (id/en, English on Sundays) verbatim from modul/kamus.py
│   ├── logging_setup.py          rotating file + console logging
│   ├── repositories/             data access (one class per domain, parameterised SQL)
│   │   ├── timers.py             daftar_timer
│   │   ├── settings.py           setting + blacklist
│   │   ├── members.py            new_members (ASL verification)
│   │   ├── profiles.py           afk, bio, me, reputasi
│   │   ├── quotes.py             qotd
│   │   ├── media.py              media
│   │   ├── rekam.py              rekam + rekam_log
│   │   └── corona.py             kawalCorona + kawalCoronaSub
│   ├── services/
│   │   ├── sholat.py             banghasan.com prayer-time API (httpx)
│   │   ├── langdetect.py         language detection via Google translate endpoint (httpx)
│   │   ├── nsfw.py               lazy NudeDetector wrapper (optional nudenet)
│   │   ├── pdf.py                ReportLab renderer for rekam PDF + media catalogue PDF
│   │   ├── corona.py             KawalCorona API client + Pillow line chart
│   │   ├── social.py             social-link helpers (pure parsing; legacy /cm /cyt)
│   │   ├── slideshow.py          httpx media download + ffmpeg slideshow (legacy /cm)
│   │   └── backup.py             sqlite backup + tar.gz archive sent to BOT_CHAT_ID
│   ├── utils/
│   │   ├── timeparse.py          /set duration, clock-time and datetime parsing
│   │   ├── spam.py               URL stripping + non-Latin spam heuristic
│   │   ├── escaping.py           MarkdownV2 escaping + name helpers
│   │   ├── safety.py             AST undefined-name checker
│   │   └── telegram_compat.py    forward_origin helpers (replaces Message.forward_from)
│   └── handlers/
│       ├── __init__.py           register_handlers() — all commands + grouped message handlers
│       ├── admin.py              /log /eval /bash /restart_pull
│       ├── timer.py              /start /set /hitung /agenda, prayer schedule, due-timer delivery job
│       ├── qotd.py               /qotd /dqotd /xqotd /rqotd /sqotd
│       ├── afk.py                /afk, AFK auto-clear (group 4), mention/reply notice (group 1)
│       ├── asl.py                new-member prompt, age check (group 5), /lupaUmur /setUmur
│       ├── langdetect.py         English-day enforcement (group 2)
│       ├── rekam.py              /baca /tulis /judul + message capture (group 3)
│       ├── media.py              /media /smedia /xmedia /rmedia
│       ├── nsfw.py               NSFW filter (group 8)
│       ├── spam.py               /spam + automatic spam filter (group 7)
│       ├── reputation/bio/me:    reputasi.py, me.py
│       ├── setting.py            /setting + username resolution for /qotd
│       ├── berita.py             /berita (Google News RSS via httpx)
│       ├── kawal_corona.py       /cor /corstat + coronavirus subscription job
│       ├── bantuan.py            /help /help_qotd /help_timer /help_jadwal_sholat
│       └── legacy.py             opt-in: /cm /cyt /usmedia /umedia /itungin
└── tests/                        unittest suite (no network, no real bot token)
```

Design rules applied:

* **Single responsibility** – each handler module owns one feature; one
  repository class per table group; external APIs and rendering live in
  services; pure helpers in utils.
* **Dependency injection** – handlers obtain a frozen `Runtime` (settings,
  repositories, services) from `context.application.bot_data["runtime"]` via
  `get_runtime(context)`; nothing imports a global `Updater` or `Bot`.
* **Async everywhere** – `httpx.AsyncClient` for HTTP, `aiosqlite` for the DB,
  `asyncio.create_subprocess_*` for git/ffmpeg/shell, `asyncio.to_thread` for
  blocking CPU work (ReportLab, PyMuPDF-free PDF rendering, Pillow charts),
  `JobQueue` instead of `threading.Thread`/`while True`.
* **Parameterised SQL** – every query uses `?` placeholders. Identity lookups
  compare `CAST(chat_id AS TEXT) = ?` so both INTEGER- and TEXT-typed legacy
  rows match. The only dynamically interpolated SQL identifiers are whitelisted
  setting column names and the reputation column.
* **No side effects at import** – `bot.main.build_application(settings)` builds
  the `Application` offline; the DB connects in `post_init`.

## Commands (parity with master: 38 commands)

`/log`, `/eval`, `/bash`, `/restart_pull`, `/start`, `/afk`, `/setbio`, `/bio`,
`/setme`, `/me`, `/qotd`, `/dqotd`, `/xqotd`, `/rqotd`, `/sqotd`, `/setting`,
`/berita`, `/baca`, `/tulis`, `/judul`, `/help`, `/help_qotd`, `/help_timer`,
`/help_jadwal_sholat`, `/agenda`, `/media`, `/smedia`, `/xmedia`, `/rmedia`,
`/set`, `/hitung`, `/rg`, `/rb`, `/cor`, `/corstat`, `/lupaUmur`, `/setUmur`,
`/spam`.

Command names are registered lowercase (`/lupaUmur` → `lupaumur`); PTB matches
command names case-insensitively.

### Message handlers and group numbers (identical to master)

| Group | Filter | Handler |
| --- | --- | --- |
| 0 | `filters.StatusUpdate.NEW_CHAT_MEMBERS` | `asl.asl` (greet / start 10-minute ASL timer) |
| 1 | mention / text_mention / reply | `afk.reply_afk` |
| 2 | `filters.ALL` | `langdetect.echo` (English-day enforcement) |
| 3 | text, video, photo, document, forwarded, sticker | `rekam.isi` (record messages) |
| 4 | `~filters.COMMAND` | `afk.sudah_nongol` (clear AFK, send sticker) |
| 5 | `filters.TEXT` | `asl.check_age` (parse ASL answer) |
| 7 | `filters.TEXT` | `spam.cekspam` (auto-ban spam when `setting spam ON`) |
| 8 | text, video, photo, document, forwarded | `nsfw.cek` (delete NSFW media when `setting nsfw ON`) |

Legacy commands that were commented out in master are available behind
`ENABLE_LEGACY_COMMANDS=true`: `/cm` (social media download), `/cyt` (YouTube),
`/usmedia`, `/umedia`, and `/itungin` (requires `MATHPIX_APP_ID`,
`MATHPIX_APP_KEY`, `WOLFRAM_APP_ID`).

### Jobs (replace the legacy threads)

| Job | Schedule | Replaces |
| --- | --- | --- |
| `timer-poll` | every 1 s | `bot_timer.timer()` thread: fires due `daftar_timer` rows (plain timers, sholat/tahajud reminders, ASL ban timers), marks `done=1` |
| `corona-poll` | every 300 s | `bot_timer.timer_corona()` (defined in master but never wired) |
| `daily-backup` | 18:00 `TZ` | `set_backup()` inside the timer loop: copies DB → `backup.db`, tars `*.py` + `database`, sends to `BOT_CHAT_ID` |

The `/restart_pull` flow still writes `/tmp/bot_restart_info.json` and
`os.execl`s the process; `post_init` edits/sends the restart confirmation
message (old `check_restart_message`).

## Features preserved (modul → new location)

| Legacy module | New location |
| --- | --- |
| `afk.py` | `bot/handlers/afk.py` |
| `asl.py` | `bot/handlers/asl.py` |
| `bantuan.py` | `bot/handlers/bantuan.py` |
| `berita.py` | `bot/handlers/berita.py` |
| `bio.py`, `me.py` | `bot/handlers/me.py` |
| `buatPdf.py`, `buatPdfMedia.py` | `bot/services/pdf.py` (`PdfService.build_rekam_pdf`, `build_media_pdf`) |
| `kalkulus.py` | `bot/handlers/legacy.py::itungin` (opt-in) |
| `kamus.py` | `bot/kamus.py` (messages copied verbatim) |
| `kawalCorona.py` | `bot/handlers/kawal_corona.py` + `bot/services/corona.py` |
| `langdetect.py` | `bot/handlers/langdetect.py` + `bot/services/langdetect.py` |
| `media.py` | `bot/handlers/media.py` (+ `cmedia` → `legacy.py::cm`) |
| `nsfw.py` | `bot/handlers/nsfw.py` + `bot/services/nsfw.py` |
| `qotd.py` | `bot/handlers/qotd.py` |
| `rekam.py` | `bot/handlers/rekam.py` |
| `reputasi.py` | `bot/handlers/reputasi.py` |
| `setting.py` | `bot/handlers/setting.py` |
| `umedia.py` | `bot/handlers/legacy.py::usmedia` / `umedia` (opt-in) |
| `timerbot31.py` methods | `bot/handlers/{timer,admin,spam,asl,langdetect,...}` |
| `config.py` (`Config`, `eksekusi`) | `bot/config.py`, `bot/db.py`, `bot/repositories/*` |
| `check_safety_code.py` | `bot/utils/safety.py` (+ root shim) |
| `app.py`, `backup.py`, `kandang_sarbot.py` | rewritten in place (async, no hardcoded secrets) |

## Database compatibility

Tables (created with `CREATE TABLE IF NOT EXISTS` in `bot/db.py`):
`daftar_timer`, `afk`, `bio`, `me`, `reputasi`, `setting`, `blacklist`,
`new_members`, `media`, `qotd`, `rekam`, `rekam_log`, `kawalCorona`,
`kawalCoronaSub`. Columns match every SQL statement in the legacy code.
Legacy ids stored as TEXT or INTEGER are matched with `CAST(... AS TEXT) = ?`.

## Environment variables

See `v3/.env.example`. Required: `TOKEN`. Optional: `BOT_ID`, `BOT_CHAT_ID`,
`SUDO_IDS`, `TZ` (default `Asia/Jakarta`), `DB_PATH`, `LOG_DIR`, `GIT_BRANCH`
(default `master`), `ICETEA`, `API_SOCMED`, `QKEY`, `MATHPIX_APP_ID`,
`MATHPIX_APP_KEY`, `WOLFRAM_APP_ID`, `MEDIA_TARGET_CHAT_ID`,
`ENABLE_LEGACY_COMMANDS`, `ENABLE_CORONA_JOB`, `ENABLE_BACKUP_JOB`.

Legacy hardcoded values moved to env: SUDO ids (now `SUDO_IDS`, defaulting to
the original three ids), the MathPix/Wolfram keys (were literals in
`modul/kalkulus.py`) and the ngrok token (was hardcoded in `v3/app.py`).

## Deliberate behaviour fixes (vs master)

These are bugs in master that would crash or misbehave; feature intent is kept:

1. `/set <YYYY-MM-DD> <HH:MM:SS> <pesan>` no longer includes the clock time in
   `pesan` (master took `text.split(" ")[2:]`).
2. `/set` with no arguments replies with the usage hint instead of raising
   `IndexError`; `/set sholat` without a city replies with the sholat help.
3. `/hitung` was registered to the infinite polling thread (`self.timer`),
   blocking a worker forever; it is now `<detik> <pesan>` timer creation.
4. `/setting` with no arguments no longer raises `IndexError` before printing
   "setting apa pak?".
5. `cekspam` and `/spam` reply before deleting the offending message (replying
   to a deleted message raises `BadRequest`, which previously triggered the
   failure path in `cekspam`).
6. Commands that look up settings no longer index `bar[0][0]` when the chat has
   no `setting` row (`nsfw.cek`, `langdetect.echo`, `check_age`).
7. `/qotd <non-numeric>` no longer raises `UnboundLocalError`.
8. Reputation rendering handles one-sided sums (`SUM(reputasi_bad)` is NULL when
   only good reputation exists).
9. `timer_poll` selects `waktu <= now AND done = 0` (idempotent catch-up)
   instead of exact-second equality; delivery failures mark the row done so one
   bad row cannot kill the loop (master's thread died on any exception).
10. KawalCorona province matching is case-insensitive; the subscription poller
    delivers when `waktu_berikutnya <= now` (master required equality, which the
    300 s job could not hit reliably). `/corstat` now actually sends the chart.
11. All SQL is parameterised (legacy string interpolation allowed quotes/
    injection problems); qotd duplicate check still matches legacy rows that
    stored `''`-escaped quotes.
12. Timers/ASL prompts use `asyncio.sleep` + background delete tasks instead of
    a blocking `time.sleep(5)` with a shared global list.
13. `/xqotd` exports to an in-memory XLSX (`BytesIO`); `/bash` and `/eval` attach
    `BytesIO` outputs instead of temp files in the working directory.
14. `/corstat` charts are drawn with Pillow (600×400 PNG) instead of
    pygal+svglib+reportlab renderPM (which needs the optional `rlPyCairo`/cairo
    system library in modern ReportLab).
15. `backup.py` is now a working restart loop; the original returned on the
    first non-zero exit. `kandang_sarbot.py` keeps its behaviour but uses
    `asyncio` subprocesses and `httpx`.
16. Bans use `Bot.ban_chat_member` (v12 `kick_chat_member` was removed); media
    `thumb` uses `thumbnail`; forwards use `Message.forward_origin` helpers.

## Known gaps / assumptions

* **No live Telegram run**: verification is offline (imports, Application build,
  handler/command parity, DB/repository tests, fake-bot timer delivery, PDF,
  archive, Flask and chart rendering). A real `TOKEN` is needed for end-to-end
  polling. Tell `TOKEN=...` and run `python3 v3/timerbot31.py`.
* `/restart_pull` still assumes the production layout from master (branch
  `master`, `GIT_BRANCH` override available, `:!config.py` exclude, `os.execl`).
* `/eval` executes synchronously on the event loop (admin-only, short
  expressions; same as master) — a long expression blocks other updates.
* `nudenet` is optional: if not installed, the NSFW filter logs a single warning
  and skips detection. It loads an ONNX model (~100 MB) on first use.
* Legacy KawalCorona API (`api.kawalcorona.com`) is dead upstream; the
  `/cor`, `/corstat` and `corona-poll` paths are implemented and unit-testable
  with it mocked, but cannot be validated against the live service.
* The legacy `/cm` social downloader, `/cyt` and `/itungin` remain opt-in and
  less tested than the always-on commands; their parsing helpers are covered by
  unit tests.
* `app.py` reads channel id `-1001162202776` by default (`MEDIA_CHAT_ID` env
  overrides). `flask_ngrok2` is optional; ngrok is used only when
  `NGROK_AUTH_TOKEN` is set.
* The legacy PDFs referenced Candara fonts (`arial_0.ttf`, `arialbd_0.ttf`,
  `ariali_0.ttf`) in `v3/` that are not in the repository. The renderer uses
  them when present and falls back to Helvetica.

## Tests

```bash
cd v3
python -m unittest discover -s tests -t .
```

Result on this branch: **51 tests, OK** (time parsing, spam heuristic, AST
safety checker, kamus, social parsing, language-detect cleanup, schema + all
repositories, fake-bot timer delivery incl. ban/sholat/failure paths,
offline Application build with exact command list / handler groups / job
names). Also verified with `py_compile`/`compileall`, `pyflakes` (clean), a
ReportLab PDF build, backup tar creation, Flask `/` request and PNG chart
rendering.
