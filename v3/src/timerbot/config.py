"""Application configuration loaded from environment variables / ``.env``.

The legacy ``v3/config.py`` created a synchronous ``Updater`` at import time.
This module is side-effect free: it only reads configuration and never talks
to Telegram or opens the database. ``BASE_DIR`` is the ``v3`` project folder
(``src/timerbot/config.py`` -> ``parents[2]``).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv

#: Project root directory (the ``v3`` folder; DB, logs, gambar live there).
BASE_DIR = Path(__file__).resolve().parents[2]

#: Superusers allowed to run ``/eval``, ``/bash``, ``/log``, ``/restart_pull``.
DEFAULT_SUDO_IDS: tuple[int, ...] = (582005141, 377596941, 926561006)


def _as_int(value: str | None) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _as_id_set(value: str | None, default: tuple[int, ...]) -> frozenset[int]:
    if value is None or value.strip() == "":
        return frozenset(default)
    return frozenset(
        int(part) for part in value.replace(";", ",").split(",") if part.strip().lstrip("-").isdigit()
    )


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_float(value: str | None) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def _parse_retention(value: str | None) -> int:
    """``TIMER_DONE_RETENTION_DAYS``: unset -> 7; 0/negative disables the sweep."""
    parsed = _as_int(value)
    return 7 if parsed is None else parsed


def _parse_message_cooldown(value: str | None) -> float:
    """``MESSAGE_COOLDOWN_SECONDS``: unset/invalid -> 3; 0/negative disables."""
    parsed = _as_float(value)
    return 3.0 if parsed is None else max(0.0, parsed)


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings."""

    token: str
    bot_id: int | None = None
    bot_chat_id: int | None = None
    api_news: str | None = None
    icetea_key: str | None = None
    sudo_ids: frozenset[int] = field(default_factory=frozenset)
    base_dir: Path = BASE_DIR
    db_path: Path = BASE_DIR / "database"
    log_dir: Path = BASE_DIR / "logs"
    gambar_dir: Path = BASE_DIR / "gambar"
    static_dir: Path = BASE_DIR / "static"
    timezone: str = "Asia/Jakarta"
    git_branch: str = ""  # empty = current checked-out branch
    restart_file: Path = Path("/tmp/bot_restart_info.json")
    api_socmed_base: str | None = None
    api_socmed_token: str | None = None
    youtube_api_key: str | None = None
    mathpix_app_id: str | None = None
    mathpix_app_key: str | None = None
    wolfram_app_id: str | None = None
    media_target_chat_id: int = -1001162202776
    drop_pending_updates: bool = True
    enable_legacy_commands: bool = False
    enable_corona_job: bool = False
    enable_backup_job: bool = True
    timer_done_retention_days: int = 7
    message_cooldown_seconds: float = 3.0
    pm2_process_name: str | None = None
    pm2_bin: str = "pm2"
    bot_api_url: str | None = None
    github_webhook_secret: str | None = None
    github_webhook_port: int | None = None
    github_notify_chat_id: int | None = None

    @property
    def log_file(self) -> Path:
        return self.log_dir / "srabat.log"

    def ensure_directories(self) -> None:
        """Create the runtime directories the bot writes into."""
        for directory in (self.log_dir, self.gambar_dir, self.static_dir):
            directory.mkdir(parents=True, exist_ok=True)


def load_settings(
    env: Mapping[str, str] | None = None,
    *,
    require_token: bool = True,
    env_file: Path | None = None,
) -> Settings:
    """Build :class:`Settings` from ``env`` (defaults to ``os.environ``).

    ``.env`` in the project directory is loaded first when present.
    """
    dotenv_path = env_file if env_file is not None else BASE_DIR / ".env"
    if dotenv_path.exists():
        load_dotenv(dotenv_path=dotenv_path, override=False)

    source: Mapping[str, str] = os.environ if env is None else env
    token = (source.get("TOKEN") or source.get("BOT_TOKEN") or "").strip()
    if require_token and not token:
        raise RuntimeError("TOKEN environment variable is not set (see v3/.env.example)")

    db_path = source.get("DB_PATH")
    log_dir = source.get("LOG_DIR")
    return Settings(
        token=token,
        bot_id=_as_int(source.get("BOT_ID")),
        bot_chat_id=_as_int(source.get("BOT_CHAT_ID")),
        api_news=source.get("APINEWS") or None,
        icetea_key=source.get("ICETEA") or None,
        sudo_ids=_as_id_set(source.get("SUDO_IDS"), DEFAULT_SUDO_IDS),
        base_dir=BASE_DIR,
        db_path=Path(db_path).expanduser() if db_path else BASE_DIR / "database",
        log_dir=Path(log_dir).expanduser() if log_dir else BASE_DIR / "logs",
        gambar_dir=BASE_DIR / "gambar",
        static_dir=BASE_DIR / "static",
        timezone=source.get("TZ") or "Asia/Jakarta",
        git_branch=(source.get("GIT_BRANCH") or "").strip(),
        restart_file=Path(source.get("RESTART_FILE") or "/tmp/bot_restart_info.json"),
        api_socmed_base=source.get("API_SOCMED") or None,
        api_socmed_token=source.get("API_SOCMED_TOKEN") or None,
        youtube_api_key=source.get("QKEY") or None,
        mathpix_app_id=source.get("MATHPIX_APP_ID") or None,
        mathpix_app_key=source.get("MATHPIX_APP_KEY") or None,
        wolfram_app_id=source.get("WOLFRAM_APP_ID") or None,
        media_target_chat_id=_as_int(source.get("MEDIA_TARGET_CHAT_ID")) or -1001162202776,
        drop_pending_updates=_as_bool(source.get("DROP_PENDING_UPDATES"), True),
        enable_legacy_commands=_as_bool(source.get("ENABLE_LEGACY_COMMANDS"), False),
        enable_corona_job=_as_bool(source.get("ENABLE_CORONA_JOB"), False),
        enable_backup_job=_as_bool(source.get("ENABLE_BACKUP_JOB"), True),
        timer_done_retention_days=_parse_retention(source.get("TIMER_DONE_RETENTION_DAYS")),
        message_cooldown_seconds=_parse_message_cooldown(source.get("MESSAGE_COOLDOWN_SECONDS")),
        pm2_process_name=(source.get("PM2_PROCESS_NAME") or "").strip() or None,
        pm2_bin=(source.get("PM2_BIN") or "").strip() or "pm2",
        bot_api_url=(source.get("BOT_API_URL") or "").strip() or None,
        github_webhook_secret=source.get("GITHUB_WEBHOOK_SECRET") or None,
        github_webhook_port=_as_int(source.get("GITHUB_WEBHOOK_PORT")),
        github_notify_chat_id=_as_int(source.get("GITHUB_NOTIFY_CHAT_ID")),
    )
