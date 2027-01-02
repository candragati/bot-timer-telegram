# bot-timer-telegram v3 — `timerbot`

Telegram group-assistant bot for the `srabatsrobot` community: timers (one-shot
and repeating), prayer-time reminders, agenda, quote-of-the-day, saved media,
chat recording to PDF, reputation, ASL/age verification for new members,
spam/NSFW filtering, English-day enforcement, and admin utilities.

This branch (`refactor/solid-async-ptb`) rewrites the original single-file
`timerbot31.py` (python-telegram-bot 12, threading, sync SQLite, `requests`) as a
**layered, fully asynchronous** package on **python-telegram-bot v22.8**
(async `Application`, `JobQueue`), `aiosqlite` and `httpx`.

Project-wide overview, command semantics and environment variables live in the
[top-level README](../README.md). This file documents the internals.

## Quick start

```bash
cd v3
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # or: pip install -e .[dev]
cp .env.example .env                     # set TOKEN (and BOT_CHAT_ID / BOT_ID)
python3 timerbot31.py                    # or: python3 -m timerbot (after pip install -e .)
```

The SQLite file `v3/database` is created automatically from the schema in
`infrastructure/database.py` (`CREATE TABLE IF NOT EXISTS`), and an existing
legacy database keeps working unchanged: same table and column names, with one
additive migration (`daftar_timer.repeat_seconds`) applied on connect.

`.gitignore` ignores a top-level `config.py`; the legacy `v3/config.py` path
remains as a compatibility shim and `v3/src/timerbot/config.py` is negated.

## Requirements and installation

### Python packages (required)

```bash
cd v3
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt      # pinned: PTB 22.8, aiosqlite, httpx, feedparser, ...
```

`requirements.txt` pins every version verified together and selects alternatives
for Python 3.10 via markers (Pillow, python-bidi, reportlab, pyflakes). Optional
extras:

```bash
pip install -e ".[viewer]"   # quart async media viewer (needs Python 3.13+)
pip install -e ".[nsfw]"     # nudenet NSFW filter (downloads an ONNX model)
pip install -e ".[heic]"     # pillow-heif for HEIC thumbnails (/cm)
pip install -e ".[youtube]"  # yt-dlp (also usable through the standalone binary)
```

### System tools

| Tool | Needed for | Install / fallback |
| --- | --- | --- |
| **ffmpeg** | merging video+audio (`bv*+ba`), audio extraction (mp3/flac/…), thumbnails | autodownloaded once to `v3/storage/ffmpeg` by `/cyt`; manual: `apt install ffmpeg`, or static build from [yt-dlp/FFmpeg-Builds](https://github.com/yt-dlp/FFmpeg-Builds/releases) → `v3/storage/ffmpeg` (chmod 755) |
| **yt-dlp** | `/cyt` YouTube downloads | `pip install yt-dlp`; if Python < 3.11 or the installed version is unusable, `/cyt` downloads the standalone `yt-dlp_linux` binary to `v3/storage/yt-dlp` |
| **deno** (or node >= 22) | YouTube JS challenge (`n`/signature) for yt-dlp | autodownloaded once to `v3/storage/deno`; override with `YTDLP_JS_RUNTIME=node:/path/to/node` or `deno:/path/to/deno` |
| **SQLite** | bot database (`v3/database`) | bundled with Python (`sqlite3`); nothing to install |
| **Telegram Bot API server** (optional) | >50 MB uploads, local file access (`BOT_API_URL`) | official `telegram-bot-api` binary + `--local`; leave `BOT_API_URL` empty to use `api.telegram.org` |

The three auto-downloads (`storage/deno`, `storage/yt-dlp`, `storage/ffmpeg`) are
version-checked and smoke-tested before use, live next to the project
(`settings.base_dir`), and are ignored by git. They only run when `/cyt` needs
them; blocked GitHub access on the server is the usual reason they fail, so
installing `ffmpeg` and `yt-dlp` through the package manager is the more
predictable route:

```bash
sudo apt-get update && sudo apt-get install -y ffmpeg
pip install -U yt-dlp            # needs Python >= 3.11 for the recent releases
/path/to/server/storage/deno --version   # or: curl -fsSL https://deno.land/install.sh | sh
```

### Python version compatibility

* **Tested:** CPython **3.10.22** (Windows target, marker-selected pins) and **3.13** (Linux x86_64) — the full 230-test offline suite passes on both. 3.11/3.12 use the same pins as 3.13; 3.14 and PyPy are untested.
* `requirements.txt` / `pyproject.toml` use `python_version` markers: on **3.10** → `Pillow==12.3.0`, `python-bidi==0.6.12`, `reportlab==5.1.0`, `pyflakes==4.0.3`; on **3.11+** → `Pillow==13.0.0`, `python-bidi==0.7.0`, `reportlab==5.2.0`, `pyflakes==4.1.0` (reportlab 5.2.0 requires `pillow>=13`).
* **`apscheduler==3.11.4` is pinned**: PTB allows 3.10.4, which raises `TypeError: Only timezones from the pytz library are supported` for `ZoneInfo`; `app.build_tzinfo()` falls back to `pytz.timezone()` when an older APScheduler is present.
* **`tzdata==2026.6`** is pinned for `zoneinfo` on Windows; `python-dateutil==2.9.0.post0` keeps 3.10 usable.
* The viewer extra (`quart==0.23.1`) requires **Python 3.13+**; `nudenet` / `pillow-heif` are optional and unpinned.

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
* Handlers talked to the database directly, so business rules could not be tested
  or reused without Telegram.

## Architecture

```
v3/
├── pyproject.toml                     project 'timerbot' (src layout, pytest config)
├── requirements.txt                   pip requirements (mirrors pyproject deps)
├── .env.example                       annotated environment template
├── timerbot31.py                      thin entry → timerbot.app.main()
├── config.py                          legacy Config shim (no Updater at import)
├── README.md                          this file
├── templates/participants.html        template used by scripts/web_viewer.py (Quart)
├── gambar/                            text assets (avatars/previews, ignored by git)
├── scripts/                           standalone runnables (sys.path → src/)
│   ├── backup.py                      asyncio supervisor (restart loop)
│   ├── kandang_sarbot.py              pm2 monitor (heartbeat) + 18:00 backup
│   ├── web_viewer.py                 optional async Quart (ASGI) media viewer
│   ├── flask_web.py                  compat alias → web_viewer.py
│   ├── certificate_render.js         Node/Skia reputation certificate renderer (/sertifikat)
│   ├── certificate_generator.html    single-file HTML generator for the same design (edit + PNG export)
│   └── check_safety_code.py           standalone AST safety checker
├── src/timerbot/
│   ├── __init__.py, __main__.py, app.py, config.py, logging_setup.py
│   ├── domain/                        pure logic: zero I/O, no Telegram imports
│   │   ├── models.py                  Timer, AgendaEntry, MediaDescriptor, QuoteRecord,
│   │   │                              RecordingSession/Entry, MediaEntry, City
│   │   ├── ports.py                   Protocol interfaces (repositories, integrations,
│   │   │                              MessengerPort)
│   │   ├── errors.py                  DomainError hierarchy (user-facing failures)
│   │   ├── timeparse.py               /set durations, clock/datetime, /repeat intervals
│   │   ├── spam.py, escaping.py, safety.py, text.py, asl.py
│   │   └── kamus.py                   id/en message catalogue (English on Sundays)
│   ├── application/                   use-case services; depend only on ports
│   │   ├── timers.py                  TimerService (schedule/repeat/agenda/cancel/
│   │   │                              complete) + TimerDeliveryService
│   │   ├── prayer.py                  PrayerService (city lookup, schedule)
│   │   ├── quotes.py                  QuoteService (+ XLSX export)
│   │   ├── media.py                   MediaService
│   │   ├── recording.py               RecordingService
│   │   ├── reputation.py              ReputationService
│   │   ├── profiles.py                ProfileService, AfkService
│   │   ├── settings.py                SettingsService (flags, english day)
│   │   ├── membership.py              MembershipService (ASL flow)
│   │   ├── english_day.py             EnglishDayService
│   │   ├── moderation.py              ModerationService (spam bans, filter gates)
│   │   ├── corona.py                  CoronaStatsService
│   │   ├── news.py                    NewsService (+ URL/HTML helpers)
│   │   └── admin.py                   /log /bash /eval helpers (no Telegram)
│   └── infrastructure/
│       ├── database.py                aiosqlite Database, schema DDL, column migrations
│       ├── fileio.py                  open_binary() helper: file open/close in a thread
│       ├── repositories/              SQLite implementations of the repository ports
│       │   ├── timers.py              daftar_timer (incl. repeat + ownership-safe delete)
│       │   ├── settings.py            setting + blacklist
│       │   ├── members.py             new_members (ASL verification)
│       │   ├── profiles.py            afk, bio, me, reputasi
│       │   ├── quotes.py              qotd
│       │   ├── media.py               media
│       │   ├── rekam.py               rekam + rekam_log
│       │   └── corona.py              kawalCorona + kawalCoronaSub
│       ├── integrations/              external APIs / heavy I/O
│       │   ├── sholat.py              banghasan.com prayer API (reused AsyncClient)
│       │   ├── langdetect.py          Google translate detection (reused client)
│       │   ├── news.py                Google News RSS via httpx + feedparser in a thread
│       │   ├── nsfw.py                lazy NudeDetector wrapper (optional nudenet)
│       │   ├── pdf.py                 ReportLab renderer for rekam PDF + media catalogue
│       │   ├── corona.py              KawalCorona API + Pillow line chart
│       │   ├── social.py              social-link parsing helpers
│       │   ├── slideshow.py           httpx media download + ffmpeg slideshow
│       │   ├── backup.py              sqlite backup + tar.gz archive (in a thread)
│       │   ├── legacy_http.py         reused httpx client for opt-in legacy commands
│       │   └── icetea.py              IceTea bridge notification for ASL
│       └── telegram/                  Telegram adapter
│           ├── runtime.py             typed DI container: Integrations / Services / Runtime
│           ├── messenger.py           MessengerPort adapter over Bot (+ UnboundMessenger)
│           ├── jobs.py                timer-poll (1 s), timer-purge (03:00), corona-poll (5 min), daily-backup (18:00)
│           ├── compat.py              forward_origin helpers (replace Message.forward_from)
│           ├── cooldown.py            per-user, per-command gate: cooldown + FIFO queue (QueueApplication)
│           └── handlers/              thin presentation layer (17 modules)
│               ├── __init__.py        register_handlers() — 42 commands + message groups 1-8
│               ├── timer.py           /start /set /repeat /hitung /agenda /hapus + prayer
│               ├── admin.py           /log (one file) /eval /bash (live rich stream) /restart /restart_pull
│               └── ../live.py          LiveRichMessage: throttled rich edit for long commands
│               ├── status.py          /status process-first report: pm2 list columns + /proc detail
│               ├── qotd.py, media.py, rekam.py, afk.py, me.py, reputasi.py, setting.py
│               ├── asl.py, langdetect.py, spam.py, nsfw.py, berita.py, kawal_corona.py
│               ├── bantuan.py         /help /help_qotd /help_timer /help_jadwal_sholat
│               ├── legacy.py          opt-in: /cm /cyt (yt-dlp card) /usmedia /umedia /itungin
└── tests/                             offline unittest suite (624 tests)
```

### Layers and dependency rule

```
app.py (composition root) ── builds PTB Application, Database, Runtime
   │
   ▼
infrastructure/telegram/   handlers, jobs, runtime container, messenger
   │  depends on ▼
application/               use-case services (TimerService, QuoteService, ...)
   │  depends on ▼
domain/                    models, ports (Protocols), errors, pure rules
   ▲  implemented by ▲
infrastructure/repositories/ (SQLite)   infrastructure/integrations/ (HTTP, PDF, ...)
```

* **`domain/`** has no I/O and no third-party imports (except `emoji` in
  `application/reputation.py`). `timeparse`, `spam`, `escaping`, `safety`,
  `text`, `asl` and `kamus` are pure functions/constants, unit-tested directly.
* **`application/`** holds all business rules and workflow. Each service takes
  its collaborators through a constructor typed with a port from
  `domain/ports.py` (e.g. `TimerService(timers: TimerRepositoryPort)`,
  `EnglishDayService(settings, blacklist, language, messenger)`). Services
  raise typed `DomainError`s (`InvalidRepeatIntervalError`, `RepeatLimitError`,
  `TimerNotFoundError`-style) and return domain models or small result
  dataclasses; they never import `telegram`, `aiosqlite` or `httpx`.
  `application/` does not import `infrastructure/` at all (verified by grep).
* **`infrastructure/`** implements the ports: `TimerRepository` satisfies
  `TimerRepositoryPort`, `SholatService` satisfies `PrayerTimesProvider`,
  `TelegramMessenger` satisfies `MessengerPort`, etc. Ports are `Protocol`s, so
  adapters need not inherit anything and tests can pass duck-typed fakes.
* **`infrastructure/telegram/handlers/`** are thin: parse Telegram arguments →
  call one application service → render the returned objects into replies.
  Grep confirms handlers contain no `repos.` access and no SQL.
* **`app.py`** is the only place that knows concrete classes: it builds the
  `Database`, the PTB `Application`, then `build_runtime(settings, database,
  application.bot)` wires `Repositories` → `Integrations` → `Services` → `Runtime`
  and stores it in `bot_data["runtime"]`.

### SOLID rationale

| Principle | How it is applied |
| --- | --- |
| **S**ingle responsibility | One module per feature. `TimerService` owns timer rules; `TimerRepository` owns `daftar_timer` SQL; `handlers/timer.py` owns Telegram formatting; `kamus.py` owns texts; `jobs.py` owns scheduling. The old 1814-line god-class is gone. |
| **O**pen/closed | New timer kinds are added by extending `Timer` / the delivery service, not by editing SQL callers. Integration ports let new providers (e.g. another prayer API) be substituted without touching `PrayerService`. |
| **L**iskov | Every repository/integration/fake used in tests is substitutable for its port (the test suite passes a `FakeBot` through `TelegramMessenger` and a stub `PdfRenderer`). |
| **I**nterface segregation | Ports are small and per-aggregate (`SettingRepositoryPort` ≠ `QuoteRepositoryPort`; `MessengerPort` holds only outbound calls services need) instead of one fat "Repository" interface. |
| **D**ependency inversion | Services depend on `Protocol`s in `domain/ports.py`; SQLite, HTTP and Telegram are injected at the composition root (`app.build_application` → `runtime.build_runtime`). |

### Runtime container

The old monolith `Runtime(settings, repos, sholat, corona, pdf, nsfw, language)`
was replaced by three typed dataclasses in `infrastructure/telegram/runtime.py`:

* `Integrations` – outbound adapters (`sholat`, `corona`, `pdf`, `nsfw`, `language`,
  `news`, `icetea`) with `aclose()` to release HTTP clients on shutdown.
* `Services` – one named attribute per application use case (`timers`, `delivery`,
  `prayer`, `quotes`, `media`, `moderation`, `recordings`, `reputation`, `profiles`,
  `afk`, `settings`, `membership`, `english_day`, `corona`, `news`).
* `Runtime` – `settings`, `services`, `integrations`, `database`, `messenger`,
  `repositories` (kept only so tests/diagnostics can reach concrete repos;
  handlers do not use it) plus `aclose()` for shutdown.

Handlers obtain it with `get_runtime(context)` from `bot_data[RUNTIME_KEY]`.

## Async design

* **Database:** `aiosqlite` connection wrapped in `Database`; every query is
  awaited and serialised with an `asyncio.Lock` so `execute`/`commit` cannot
  interleave. No sync `sqlite3` in request paths — only `integrations/backup.py`
  (inside `asyncio.to_thread`); the standalone viewer uses `aiosqlite` too.
* **HTTP:** one `httpx.AsyncClient` is created at startup
  (`integrations/shared_http.create_shared_client()`) and injected into
  `SholatService`, `CoronaService`, `LanguageDetector`, `NewsClient`,
  `IceTeaBridge` and `LegacyHttpClient`; services never close it — `Runtime.aclose()`
  closes the single pool on `post_shutdown`. TLS verification is disabled globally:
  `timerbot._httpx_defaults` patches `httpx.Client`/`AsyncClient` defaults to
  `verify=False` on package import, and `build_application` passes
  `HTTPXRequest(httpx_kwargs={"verify": False})` to PTB (Bot API requests).
* **CPU / blocking work in `asyncio.to_thread`:** ReportLab PDF rendering
  (`PdfService` fetches rows async, renders in a thread), Pillow chart rendering
  (`CoronaService.render_chart_async`), NudeDetector inference
  (`NsfwService.analyse`), `feedparser.parse`, SQLite backup + tar creation,
  openpyxl workbook build (`QuoteService.export_xlsx`), log file reads/writes and
  AST safety checks in admin handlers, `/eval` code execution
  (`capture_output` runs in a thread; see the caveat below), and every outbound
  file upload (`infrastructure/fileio.open_binary()` opens/closes the file in a
  thread).
* **Subprocesses:** `asyncio.create_subprocess_exec/shell` for git, shell
  commands and ffmpeg; `scripts/backup.py` and `scripts/kandang_sarbot.py` use
  asyncio subprocesses too.
* **Scheduling:** PTB `JobQueue` replaces the polling thread and the backup
  thread: `timer-poll` every second, `timer-purge` daily at 03:00 (deletes
  `daftar_timer` rows with `done = 1` older than `TIMER_DONE_RETENTION_DAYS`,
  default 7), `corona-poll` every 300 s, `daily-backup` at 18:00 `TZ`.
  Auto-deleting ASL prompts run through `Application.create_task` +
  `asyncio.sleep` instead of `time.sleep(5)` (the application tracks and awaits
  them on shutdown; plain `asyncio.create_task` drops them on GC).
* **No `time.sleep`, `threading`, `requests` anywhere** in `src/` (verified by
  grep); no sync network or sleep calls remain in handlers.
* **Shutdown:** `post_shutdown` awaits `runtime.aclose()` (integration clients +
  database).
* **Fresh start:** `DROP_PENDING_UPDATES` (default `true`) is passed to
  `run_polling(drop_pending_updates=...)`, so updates that queued while the bot
  was offline are discarded instead of being replayed as a burst of old
  commands; set `false` to process the backlog after an outage.
* **Per-user, per-command message gate (cooldown + FIFO queue):**
  `infrastructure/telegram/cooldown.py` defines `QueueApplication` (wired via
  `ApplicationBuilder.application_class`) and overrides `process_update`, which
  wraps the whole handler chain for one update, so every message handler is
  covered and the key's `asyncio.Lock` is released in a `finally` even when a
  handler raises. The gate key is `(user, command)`: the command is parsed from
  the message text/caption (`/cm@Bot args` → `cm`, lowercased) and non-command
  messages use the empty string, so different commands have independent
  cooldowns and queues. One message per key per `MESSAGE_COOLDOWN_SECONDS`
  (default 3, `0` disables the cooldown) is admitted; further messages inside
  the window are dropped. A message that passes the cooldown while the same
  key's earlier update is still running waits on that key's lock and runs after
  it finishes (FIFO, max `MessageGate.MAX_PENDING = 5` updates pending per key;
  extras are dropped). The user part is `effective_user.id`, falling back to
  `sender_chat.id` then the chat id. Non-message updates (callback queries,
  membership changes) bypass the gate.
* **Bot API endpoint:** the PTB `Application` always polls and sends through the
  official `https://api.telegram.org` endpoint (lowest latency). `BOT_API_URL`
  (optional, e.g. `http://127.0.0.1:8082/` for a `--local` Local Bot API Server)
  is registered via `botapi.install_large_file_fallback`: a `Bot._post` wrapper
  catches `BadRequest` matching "file is too big"/413, rewinds the InputFile
  handles and replays the same call against the local server with long upload
  timeouts (2 GB limit). `sendRichMessage`/webhook notifications still post to
  `BOT_API_URL` when set.
* **Timer poll:** deliveries in one tick run concurrently (`asyncio.gather`), so
  one slow Telegram send cannot stretch the 1 s poll past its interval and make
  APScheduler log `skipped: maximum number of running instances reached`; the job
  allows `max_instances=3` and `claim()` keeps overlapping ticks duplicate-free.
* **Corona poll:** off by default (`ENABLE_CORONA_JOB=true` to enable). The
  upstream KawalCorona API no longer resolves, so a network error is logged as a
  one-line warning per subscription instead of a traceback every 5 minutes.
* **Rich help:** `/help`, `/help_timer`, `/help_qotd`, `/help_jadwal_sholat`
  are sent via `sendRichMessage` (tables + `<details>` legacy tray) through
  `infrastructure/telegram/rich.py`; if the server rejects the rich call they
  fall back to a plain reply. `/help` lists every registered command (asserted by
  a test against the built handler set).
* **Bot API feature demos:** `/ex_rich_text` (rich HTML), `/ex_button` (inline
  keyboard + callback), `/ex_markup` (Markdown entities), `/ex_poll`, `/ex_dice`,
  `/ex_location` in `handlers/example.py`; use them to check what the current
  Bot API/client renders. PTB 22.8 speaks Bot API 10.0, so `sendRichMessage`
  (10.1) is not available through the library yet.
* **GitHub push notifications:** `cloudflare/github-webhook` is the deployed
  receiver (webhook primary; the cron poller is opt-in via `GITHUB_POLL_CRON`).
  Locally, set `GITHUB_WEBHOOK_SECRET`, `GITHUB_WEBHOOK_PORT` and
  (optionally) `GITHUB_NOTIFY_CHAT_ID`; the bot then serves
  `POST /api/git_webhook` itself and posts every `push` as a Telegram HTML
  message (`domain/github_webhook.py` verifies `X-Hub-Signature-256`, ignores
  `ping`/other events, escapes commit text). `scripts/web_viewer.py` mounts the
  same route when those env vars are set. Point the repo's GitHub webhook at
  `http://<host>:<port>/api/git_webhook` (content type `application/json`).
* **Test coverage:** `tests/support.py` provides fake Telegram objects and an
  in-memory Runtime with stubbed HTTP integrations; `tests/test_handlers_features.py`
  and `tests/test_handlers_flows.py` drive every command/message handler
  end-to-end, `tests/test_services.py` covers the use cases and pure helpers and
  `tests/test_race_conditions.py` the concurrency guarantees. Run with coverage:
  `coverage run --source=timerbot -m unittest discover -s tests && coverage report`.
* **Race safety (SQLite):** a single connection guarded by an `asyncio.Lock`,
  WAL on file databases (`synchronous=NORMAL`, `foreign_keys=ON`,
  `busy_timeout=5000`). Sequences that must not interleave run inside
  `Database.transaction()`; `Database.insert()` returns the new rowid
  atomically (the old `execute` + `SELECT last_insert_rowid()` pair could return
  another coroutine's id); timer delivery *claims* the row
  (`UPDATE ... WHERE done = 0 AND waktu <= ?`) before sending, so a slow send or
  a second poll can never deliver the same timer twice; `/repeat`'s limit check
  and insert share one transaction. Covered by `tests/test_race_conditions.py`.
* **Caveat:** `/eval` executes admin-supplied Python in a worker thread;
  `capture_output` redirects process-wide `sys.stdout`/`sys.stderr`, so log lines
  emitted while it runs can appear in the captured output. This is documented in
  the handler docstring.

## Database schema and migrations

Tables (created with `CREATE TABLE IF NOT EXISTS` in `infrastructure/database.py`):
`daftar_timer`, `afk`, `bio`, `me`, `reputasi`, `setting`, `blacklist`,
`new_members`, `media`, `qotd`, `rekam`, `rekam_log`, `kawalCorona`,
`kawalCoronaSub`. Column sets match the SQL of the legacy code. Legacy ids stored
as TEXT or INTEGER are matched with `CAST(... AS TEXT) = ?`.

Additive migrations are declared in `COLUMN_MIGRATIONS` and applied by
`Database.apply_migrations()` after the DDL on every connect:

| Table | Column | Definition | Purpose |
| --- | --- | --- | --- |
| `daftar_timer` | `repeat_seconds` | `INTEGER DEFAULT 0` | `/repeat` interval in seconds; `0` = one-shot |

The migration checks `PRAGMA table_info(table)` and issues
`ALTER TABLE ... ADD COLUMN` only when the column is missing, so it is
idempotent and safe on legacy database files (covered by
`tests/test_db.py::MigrationTests`).

`daftar_timer.rowid` is the user-facing timer id shown in `/agenda` and accepted
by `/hapus`. Deletes filter on `rowid AND chat_id AND user_id`, so a member can
only remove their own timers in that chat. Repeating timers stay `done = 0`;
after delivery `TimerService.complete()` moves `waktu` to `now + repeat_seconds`
(`reschedule`) instead of marking them done. One-shot timers are marked `done = 1`.

## Timer semantics

* `/set` and `/hitung` create one-shot rows (`repeat_seconds = 0`).
* `/repeat <durasi|HH:MM:SS> <pesan>` validates: interval ≥ `MIN_REPEAT_SECONDS`
  (5 s), message non-empty, active repeating timers for the user in that chat <
  `MAX_REPEATS_PER_USER` (10); all constants live in `application/timers.py`.
* The `timer-poll` job selects `done = 0 AND waktu <= now` ordered by
  `waktu, rowid` (idempotent catch-up, served by `idx_daftar_timer_due`). For each
  due row `TimerDeliveryService.deliver()` builds the message (prayer template,
  ban action or plain `pesan - [name](tg://user?id=…)`), sends it via the
  messenger port, then calls `TimerService.complete()`: repeating → reschedule, one-shot →
  mark done. Delivery failures still complete the row so one bad row cannot kill
  the loop.
* `/agenda` shows `#id`, due time, message, `[ulang tiap <interval>]` for
  repeating timers and the overdue marker. Overdue one-shots are marked done;
  overdue repeats stay pending for the poller.
* `/hapus <id>` deletes one owned row (any state). `/hapus all` prints the count
  and asks for `/hapus all ya`; the confirmed form deletes all owned rows.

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
   instead of exact-second equality.
10. KawalCorona province matching is case-insensitive; the subscription poller
    delivers when `waktu_berikutnya <= now` (master required equality, which the
    300 s job could not hit reliably). `/corstat` now actually sends the chart.
11. All SQL is parameterised; qotd duplicate check still matches legacy rows that
    stored `''`-escaped quotes.
12. Timers/ASL prompts use `asyncio.sleep` + background delete tasks instead of
    a blocking `time.sleep(5)` with a shared global list.
13. `/xqotd` exports to an in-memory XLSX (`BytesIO`); `/bash` and `/eval` attach
    in-memory outputs instead of temp files in the working directory. `/bash`
    streams output into a rich status message (throttled to one edit per 3 s,
    forced final render, 32 768-char rich ceiling) and `/log` sends exactly one
    file instead of every file in `logs/`. `/log -cut 20 | grep kata` pipes the
    selected lines through shell filters (`grep`, `tail`, `wc -l`, ...).
    `/log -show` renders a rich table of
    the log files with readable sizes; `/log -purge` truncates the active log
    (unlinking it would orphan the open file descriptor).
    `/log -cut ...` results are rich messages: a header line (file, line count,
    filter) plus the log body inside a ``` fence (the fence wraps only the body,
    never the whole message); the `wait...` placeholder is edited via
    `editMessageText.rich_message`, and if that is rejected the rich result is
    sent and the placeholder deleted (still one bubble). `render_log_markdown`
    builds the payload.
    Every `/log` output (text and document) is IP-redacted: `redact_ips` masks
    IPv4 quads to `168.-.-.-` (first octet kept) and IPv6 to `2001::-:-`; the
    same filter runs at write time via `RedactingFormatter`, so old lines on
    disk are masked too. `/log` edits the `wait...` placeholder in place
    instead of sending a second bubble.
    Logging now keeps **one file**: `CappedFileHandler` appends to `srabat.log`
    and, once it reaches `LOG_MAX_BYTES` (10 MB), drops the **oldest half** of
    the content from the middle line boundary and keeps the newest lines;
    `RotatingFileHandler`'s `srabat.log.1..5` backups are gone and any leftovers
    are deleted at startup (`_remove_rotated_backups`).
14. `/corstat` charts are drawn with Pillow (600×400 PNG) instead of
    pygal+svglib+reportlab renderPM (which needs the optional `rlPyCairo`/cairo
    system library in modern ReportLab).
15. `backup.py` is a working restart loop; the original returned on the first
    non-zero exit. `kandang_sarbot.py` keeps its behaviour but uses `asyncio`
    subprocesses and `httpx`.
16. Bans use `Bot.ban_chat_member` (v12 `kick_chat_member` was removed); media
    `thumb` uses `thumbnail`; forwards use `Message.forward_origin` helpers.
17. Timer ids are exposed to users (`/agenda`) and used for deletion; all
    mutations are scoped to `(chat_id, user_id)`.

## Deployment

* **Entry points:** `python3 timerbot31.py`, `python -m timerbot` (after
  `pip install -e .`), or the console script `timerbot`.
* **Supervision:** `python3 scripts/backup.py` restarts the bot on exit.
  `python3 scripts/kandang_sarbot.py` is a **monitor only** (never starts the bot,
  never calls `getUpdates`; it uses the same token for `sendMessage`):
  every `KANDANG_INTERVAL` (10 s) it reads `pm2 jlist` for `KANDANG_PM2_NAME`
  (default `timerbot31`) plus the bot's `timerbot.heartbeat` file.
  - status not `online` → HTML report (status, exit code/signal, restarts, last
    uptime, heartbeat age, error-log tail); pm2 owns the autorestart, kandang
    only runs `pm2 restart <name>` when it stays dead longer than
    `KANDANG_DEAD_GRACE` (60 s); after a restart it polls up to
    `KANDANG_ONLINE_WAIT` (25 s) for `online`, and the "masih <status> setelah
    restart" report carries the same exit code + error-log tail;
  - while the bot is dead (`KANDANG_TAKEOVER`, default on) kandang answers
    `/status`, `/error`, `/ping`, `/restart_pull` (and `/restart`) itself via
    `getUpdates` (free when the bot is not polling; stopped before the restart).
    `/restart_pull` runs `git pull` in the project dir, `pm2 restart <name>`,
    waits for `online` and replies with the pull output + result, so a fix pushed
    to GitHub can be deployed straight from chat while the bot is down;
  - `online` but heartbeat older than `KANDANG_STUCK_TIMEOUT` (90 s) → report
    STUCK + `pm2 restart` right away;
  - `restart_time` bumped (pm2 auto-restarted a crash) → report the crash with
    the last `exit_code` and log tail.
  Reports go to `BOT_CHAT_ID`, then "✅ online lagi" when the restart worked
  (`KANDANG_COOLDOWN`, default 600 s, throttles repeats). It also uploads the
  source+database archive daily at 18:00.
  Run it as its own pm2 app: `KANDANG_PM2_NAME=timerbot31 pm2 start
  scripts/kandang_sarbot.py --name kandang`.
* **Media viewer:** `python3 scripts/web_viewer.py` (async Quart/ASGI) serves
  `templates/participants.html` (`MEDIA_CHAT_ID` selects the chat, `DB_PATH` the
  database, optional `NGROK_AUTH_TOKEN` exposes it through ngrok when `pyngrok`
  is installed; `PORT` defaults to 5000). `scripts/flask_web.py` is a compat alias.
* **Restart from chat:** `/restart` (SUDO) restarts the bot: when
  `PM2_PROCESS_NAME` is set it runs `pm2 restart <name>` (so the PM2 supervisor
  owns the new process), otherwise it re-execs itself with `os.execl`.
  `/restart_pull` (SUDO) shows the active branch in every status edit
  (`Branch aktif: <branch>`, plus `→ target: <branch>` when the resolved pull
  target differs), fetches, AST-checks changed `.py` files with
  `domain.safety.check_code_safety`, pulls, writes
  `/tmp/bot_restart_info.json`, then hands off to `pm2 restart` (or `os.execl`
  when PM2 is unset); `post_init` edits the status message once the bot is
  online again with a full report (uptime since the request, branch, short
  commit, reason, Python/bot version, pid) or falls back to a new message.
  A failing `pm2 restart` falls back to `os.execl` so the new code still starts.
* **Backups:** `daily-backup` job (18:00 `TZ`) copies the DB and tars `*.py` +
  database, then sends it to `BOT_CHAT_ID`.

## Testing

```bash
cd v3
python -m unittest discover -s tests -t . -v     # offline, no token, no network
python -m compileall -q src scripts
python -m pyflakes src scripts tests             # clean
```

Result on this branch: **624 tests, OK** (2 skipped; coverage ~68% of `src/timerbot`), pyflakes clean, compileall clean.
Coverage includes:

| File | Focus |
| --- | --- |
| `test_timeparse.py` | `/set` durations, clock/datetime, `/repeat` interval parsing + formatting |
| `test_spam.py`, `test_safety.py`, `test_helpers.py` | spam heuristics, AST safety checker, kamus completeness, social parsing, language-detect cleanup, English-day window |
| `test_db.py` | schema tables, `repeat_seconds` column, ownership-safe delete, delete-all, repeat counting, legacy-DB migration + idempotency, settings/qotd/rekam repositories |
| `test_timers.py` | `TimerService`: schedule, repeat guards (min interval, empty message, per-user limit), ownership-enforced cancel, cancel-all, agenda overdue logic, complete/reschedule |
| `test_timer_delivery.py` | fake-bot delivery: plain message, repeating reschedule + second fire + `/hapus` stop, sholat template, ban, failed ban |
| `test_commands_timer.py` | handler-level `/set`, `/repeat`, `/agenda`, `/hapus`, `/hapus all` flows through services to replies |
| `test_registration.py` | offline `build_application`: 42 commands (38 legacy parity + `/repeat` + `/hapus` + `/restart` + `/status`), handler groups 0–8, job names, runtime wiring, opt-in legacy commands |
| `test_message_cooldown.py` | per-user, per-command message gate: cooldown window/drop, independent buckets per command, FIFO queue behind a slow same-command update, per-user concurrency, queue cap, callback bypass, `MESSAGE_COOLDOWN_SECONDS` parsing, `QueueApplication` registration |

Also verified manually: ReportLab PDF build, Quart `GET /` with the template,
script modules import in a subprocess, `timerbot31.py`/`config.py` shims import.

## Known gaps / assumptions

* **No live Telegram run on this branch:** verification is offline (imports,
  Application build, handler/command parity, DB/repository/migration tests,
  fake-bot delivery, handler flows, PDF, Quart). A real `TOKEN` is needed for
  end-to-end polling.
* `/restart_pull` resolves the branch automatically: `GIT_BRANCH` when it
  exists on the remote, otherwise the checked-out branch; files deleted
  upstream are skipped instead of failing the syntax check. It still keeps the
  production layout (`:(exclude,glob)**/config.py` exclude, `os.execl`) and was exercised only
  against mocked git output.
* `nudenet` is optional: if not installed, the NSFW filter logs a single warning
  and skips detection. It loads an ONNX model (~100 MB) on first use;
  `NsfwService.aclose()` (called from `Integrations.aclose()` on shutdown) drops
  the detector and runs `gc.collect()` so the model is not held forever.
* Legacy KawalCorona API (`api.kawalcorona.com`) is dead upstream; the `/cor`,
  `/corstat` and `corona-poll` paths are implemented and unit-testable with it
  mocked, but cannot be validated against the live service.
* The legacy `/cm` social downloader, `/cyt` and `/itungin` remain opt-in and
  less tested than the always-on commands; their parsing helpers are covered by
  unit tests. `/cm <link>` calls the socmed Worker (`API_SOCMED` +
  `API_SOCMED_TOKEN`) for Instagram/TikTok/Facebook/X/Reddit, sends a
  `⏳ processing…` placeholder (edited on error/no media, deleted after the media
  is sent) and builds captions as link + `@username (Full Name)` + caption text,
  trimmed to 1024 chars with `...`. `/cyt` no longer depends on the dead qiospay API: it downloads
  with `yt-dlp` (optional `pip install yt-dlp`; `QKEY` is used only when set)
  and sends a metadata card: video/audio with a caption (title, channel,
  uploaded, duration, views, format, size), a JPEG thumbnail, and an inline
  keyboard (MP3/AAC/FLAC/WAV/OPUS/OGG, 144p-1080p, Watch on YouTube). The
  buttons call back into `yt|kind|video_id|value` (`yt_callback`).
  Install the optional deps on the server once with
  `/bash pip install yt-dlp` (ffmpeg must already be on PATH; the bot passes
  `ffmpeg_location` automatically). `--cookies <url>` or a reply to a cookies
  file stores a YouTube session (Netscape `.txt`, JSON export, or Chrome
  `chrome-net-export-log.json`): parsed into `storage/youtube_cookies.txt`,
  its absolute path kept in the `bot_config` table, the old file replaced. A
  URL is HEAD-checked first (HTML pages / non-2xx / >64 MB rejected) and
  yt-dlp gets a throwaway temp copy because it rewrites the cookie file. The
  JS challenge needs both a JS runtime (`node`/`deno`) and
  `remote_components: ["ejs:github"]`, otherwise formats fail (the JS runtime
  is searched on PATH, then nvm/volta/fnm/`~/.hermes/tools`, or set
  `YTDLP_JS_RUNTIME=node:/path`). Cookies are validated against youtube.com
  BEFORE the file is written: `LOGGED_IN:true` + `USER_ACCOUNT_NAME` must be
  present, otherwise the upload is rejected ("Cookies invalid") and the old
  working file/DB pointer stay untouched; on success the report shows the
  account name. yt-dlp failures get an actionable hint (cookies / JS runtime).
- **JS runtime bootstrap**: `/cyt` calls `ensure_js_runtime()` before downloading.
  When node/deno/bun is nowhere on PATH or the usual install dirs, the official
  deno release is downloaded once to `<project>/storage/deno` (chmod 755) and
  reused; status is edited (`⏳ Tidak ada JS runtime ... mengunduh deno sekali`).
  Reproduced: with an empty PATH the `fKRmN7Ro1B0` probe fails
  `Requested format is not available`; after the bootstrap it lists 26 formats.
  Runtimes are version-checked against yt-dlp's minimums (node >= 22.0.0,
  deno >= 2.3.0, bun >= 1.2.11 — `utils/_jsruntime.py`); an older binary is
  silently ignored by yt-dlp and looks identical to having no runtime, so an
  old `node` on PATH no longer shadows a working deno. Separately, yt-dlp
  builds 2026.10.21/2026.10.26 list **zero** YouTube formats (the `web` client
  was temporarily removed, #18131); `ytdlp_broken()` flags that window and the
  failure hint tells the user to run `/bash pip install -U yt-dlp`
  (verified: 2026.10.21/26 fail, 2026.11.23 -> 31 formats). yt-dlp >= 2026.10.26
  also requires **Python >= 3.11**, so a bot on Python 3.10 can never pip-upgrade
  past the broken build: when the Python module is unusable, `/cyt` downloads the
  self-contained `yt-dlp_linux` binary once to `<project>/storage/yt-dlp`
  (`ensure_ytdlp_binary`, `use_binary()`, `YTDLP_BINARY` overrides) and probes,
  downloads and thumbnails through it (`--print-json`, `--js-runtimes`,
  `--remote-components ejs:github`). The `🔧` line then says
  `backend binary yt-dlp_linux`. The deno installed in `storage/deno` is part of
  the deno candidate list (so it is evaluated before any node on PATH), and a
  runtime that yt-dlp accepts but that cannot solve the challenge (a node
  wrapper rejecting `--permission`) is retried with the next supported runtime
  (`_runtime_choices` / `_binary_attempts`); non-challenge errors are not
  retried. The binary error keeps the whole stderr tail (the generic last line
  alone hid "n challenge solving failed"). The binary is launched WITHOUT
  `--no-warnings`: yt-dlp prints the real reason a runtime failed
  ("Error solving 2 challenge requests using deno provider: ...") as a
  WARNING. `runtime_smoke_test()` pipes a one-line script through every
  candidate runtime, so a deno that answers `--version` but cannot execute
  (corrupt cache, truncated binary) is rejected and `ensure_js_runtime()`
  re-downloads it. `YTDLP_JS_RUNTIME` is validated too: a stale env var pointing
  at a deleted binary (`deno:/…/storage/deno` that no longer exists) is ignored
  instead of being reported as the active runtime. `clean_error()` strips
  control characters and yt-dlp's huge `requests = [...]` repr from chat
  errors (the sig-challenge dump used to arrive as `\x00\x01\x02…`). The deno
  install dir is `settings.base_dir/storage/deno` (never cwd-relative):
  `project_roots()` enumerates BASE_DIR, the cwd and their parents, a read-only
  root falls back to the first writable one, downloads are streamed with a
  Content-Length check (a truncated 43 MB zip used to fail silently), and the
  status shows the target path plus the install error. Failures are reported with
  a real traceback: `LAST_INSTALL_TRACEBACK` (auto-install exception, logged and
  quoted in the chat status) and `LAST_FAILURE_TRACEBACK` (probe/download
  exception, also quoted); a probe exception no longer escapes the handler.
  The deno smoke test gives deno a private `DENO_DIR` under `storage/`, retries
  a time-out once with a 3x longer limit, and keeps the binary on a time-out
  instead of re-downloading 43 MB. `/cyt` stops right after a failed runtime
  install instead of trying to download anyway. **PM2 environment**: PM2 exports
  `NODE_CHANNEL_FD=3` to its children and deno aborts with `Failed to open IPC
  channel from NODE_CHANNEL_FD (3): fd is not from BiPipe` (reproduced locally
  with that one variable). The module strips `NODE_CHANNEL_FD`,
  `NODE_CHANNEL_SERIALIZATION_MODE` and `NODE_UNIQUE_ID` from `os.environ` at
  import and every subprocess (runtime version check, smoke test, yt-dlp
  binary) gets `child_env()` without them. A missing output file is no
  longer a bare string: `_missing_file_error()` reports the path yt-dlp
  claimed (`_filename`), the path checked, the temp `out_dir`, its directory
  listing, `ext`/`format_id`/`id`, and writes a `LAST_FAILURE_TRACEBACK` block
  that the chat shows.
- **ffmpeg bootstrap**: merging `bv*+ba` needs ffmpeg; without it yt-dlp leaves
  `.fNNN.mp4`/`.fNNN.webm` fragments and reports the merged file name that never
  exists (reproduced locally with a bogus `--ffmpeg-location`). `/cyt` therefore
  calls `ensure_ffmpeg()` (static build from yt-dlp/FFmpeg-Builds into
  `storage/ffmpeg`, chmod 755) and `_missing_file_error()` detects fragments +
  missing ffmpeg and says so (`ffmpeg tidak terpasang — video+audio tidak bisa
  di-merge`). `ffmpeg_location()` now also looks in `storage/ffmpeg` and the
  bundled tools dir. Thumbnails are scaled to <= 320 px (Telegram drops a
  video thumbnail above that; audio still accepted 1280x720).
- **Per-user buttons + click lock** (`legacy.py`): ``callback_data`` carries the
  ``/cyt`` caller id (``yt|kind|id|value|uid``); another user pressing it gets a
  ``show_alert`` "Tombol ini milik pemilik perintah /cyt" and nothing is
  downloaded. ``_YT_LOCKS`` maps ``(chat, user, video)`` to an
  ``asyncio.Lock``; a second tap while one download runs is answered
  "Masih mengunduh, tunggu selesai..." and dropped (the lock is removed after
  the run so the dict stays bounded). ``/cyt`` itself is locked per
  ``(chat, user, url)``.
- **Live progress** (`youtube.py` + `legacy.py`): the binary path adds
  ``--newline --progress --progress-template "download:__TB__ status|downloaded|
  total|total_estimate|speed|eta|title"`` (``--no-progress`` was removed from the
  shared args, it cancelled the template) and :func:`_run_binary` reads stdout
  line by line (``Popen``, not ``subprocess.run``) so samples stream while the
  file downloads. The Python path uses ``progress_hooks``. ``_LiveStatus``
  coalesces samples into one Telegram edit per 1.5 s and schedules the edit
  thread-safely on the bot loop (progress hooks run in the ``to_thread``
  worker). ``render_download_status`` shows a 10-cell bar, percent, size,
  speed (``format_speed``) and ``ETA`` (``format_eta``); a 5 s ``_tick_status``
  keeps an elapsed line moving while a slow phase has no samples. Upload shows
  ``render_upload_status`` via an ``_UploadTracker`` that wraps the file handle
  passed to ``InputFile(read_file_handle=False)`` and counts the bytes httpx
  reads.
- **Phase + speed**: `_run_binary` also parses yt-dlp's phase lines
  (`Solving JS challenges`, `Sleeping 5.00 seconds as required by the site`,
  `Destination:`, `ExtractAudio`) and emits `stage:*` progress so the status
  moves during the 3-9 s before the first byte (helpful because YouTube forces
  a 5 s preroll wait on a cold URL; a second run of the same URL skips it).
  `--concurrent-fragments $(worker_count())` adds parallel workers tuned to the
  VPS (`YTDLP_WORKERS`, default min(cpu,8), half under 2 GiB RAM); a watchdog
  kills a download with no output for `YTDLP_STALL` seconds (default 120) and
  `YTDLP_TIMEOUT` caps the whole run (default 600).
- **Fast thumbnail**: `thumbnail_sync(video_id=...)` fetches
  `i.ytimg.com/vi/<id>/{maxres,hq,mq}default.jpg` directly (0.06 s, no yt-dlp
  extraction, no cookies/JS runtime) and only falls back to the extractor URL
  when those fail; every thumbnail is scaled to <= 320 px.
- **Upload ceiling** (`youtube.upload_limit`): 50 MB on the official Bot API;
  for a local Bot API server running ``--local`` the documented ceiling is
  2000 MB, and the default cap is **1900 MB** (`LOCAL_UPLOAD_LIMIT -
  UPLOAD_HEADROOM_BYTES`) so the multipart envelope never pushes a file over
  the server limit. ``YTDLP_MAX_FILESIZE_MB`` overrides either. Both ``/cyt``
  and the button callback pass it as ``max_filesize`` so yt-dlp aborts
  oversized streams before the upload.
- **Throttle fixes** (`_LiveStatus`): (1) a sample inside the 1.5 s window used
  to be dropped forever — yt-dlp emits its whole sample burst in ~0.2 s, so the
  message stayed at the first text ("0.0%", "10 dtk berjalan"); now the newest
  text is flushed with a trailing timer (``call_later``) and a burst collapses
  into one edit with the final values; (2) the idle ``_tick_status`` (5 s
  "X dtk berjalan" line) overwrote the live bar because it passed
  ``progress=None``;  ``_LiveStatus.update(progress=True)`` records the sample
  time and the ticker skips while a sample arrived in the last 10 s.
- **No duplicate status bubbles** (`_edit_status_text`): a failed edit used to
  fall back to ``send_message``, which turned "message is not modified" (the
  text is already on screen) and "message to edit not found" (status deleted
  after the upload) into a *new* message — the 100% bubble followed by a fresh
  0.0% message. "not modified" is now treated as success, an edit failure is
  only logged (never re-sent), and ``_LiveStatus.cancel()`` drops any pending
  timer flush before the status is deleted.
  Pressing a format button removes that button from the source message
  (``edit_message_reply_markup`` rebuilt without it, ``_drop_button``) and
  ``build_keyboard(exclude="audio|mp3")`` omits it from the keyboard of the
  newly sent media too. The failure hint ends
  with a `🔧` diagnostic line naming the chosen runtime and any rejected ones
  (`ditolak: node 18.19.0 @ /path (butuh >= 22.0.0)`). The lookup resolves
  against the package `BASE_DIR`, not the process cwd (PM2 starts the bot from
  elsewhere), and `TIMERBOT_BASE_DIR` overrides it.
  Manual install: download deno to `v3/storage/deno`, chmod 755, or put
  `YTDLP_JS_RUNTIME=deno:/abs/path` in `.env`.
* `scripts/web_viewer.py` reads channel id `-1001162202776` by default
  (`MEDIA_CHAT_ID` env overrides) and uses `templates/` relative to the project
  root.
* The legacy PDFs referenced Candara fonts (`arial_0.ttf`, `arialbd_0.ttf`,
  `ariali_0.ttf`) in `v3/` that are not in the repository. The renderer uses
  them when present and falls back to Helvetica.
