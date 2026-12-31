"""Async standalone media viewer (legacy ``v3/app.py``) built on Quart.

Run with ``python3 scripts/web_viewer.py``. The SQLite database is opened
read-only per request with ``aiosqlite``, so it is safe to run while the bot is
polling. Set ``NGROK_AUTH_TOKEN`` to expose it through ngrok when the optional
``pyngrok`` package is installed. Templates are read from ``v3/templates``.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from quart import Quart, render_template

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = str(_PROJECT_ROOT / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import aiosqlite  # noqa: E402

from timerbot.config import BASE_DIR  # noqa: E402

DEFAULT_MEDIA_CHAT_ID = "-1001162202776"
MEDIA_QUERY = (
    "SELECT media_tipe, media_keyword, media_id, thumb_id, image_size FROM media "
    "WHERE CAST(chat_id AS TEXT) = ?"
)
DB_TIMEOUT = 10.0


def create_app(db_path: str | Path | None = None, media_chat_id: str | None = None) -> Quart:
    """Create the Quart application bound to ``db_path`` (default: v3/database)."""
    app = Quart(
        __name__,
        static_url_path="/static",
        template_folder=str(Path(BASE_DIR) / "templates"),
    )
    database = (
        Path(db_path)
        if db_path is not None
        else Path(os.environ.get("DB_PATH") or BASE_DIR / "database")
    )
    chat_id = media_chat_id or os.environ.get("MEDIA_CHAT_ID") or DEFAULT_MEDIA_CHAT_ID

    secret = os.environ.get("GITHUB_WEBHOOK_SECRET")
    token = os.environ.get("TOKEN") or os.environ.get("BOT_TOKEN")
    notify_chat = os.environ.get("GITHUB_NOTIFY_CHAT_ID") or os.environ.get("BOT_CHAT_ID")
    if secret and token and notify_chat and str(notify_chat).lstrip("-").isdigit():
        from timerbot.infrastructure.integrations.github_webhook import (
            register_webhook_route,
            telegram_notifier,
        )

        register_webhook_route(
            app, secret, telegram_notifier(token, int(notify_chat), os.environ.get("BOT_API_URL"))
        )

    @app.route("/")
    async def media():  # pragma: no cover - template rendering not exercised in tests
        async with aiosqlite.connect(
            f"file:{database}?mode=ro", uri=True, timeout=DB_TIMEOUT
        ) as connection:
            cursor = await connection.execute(MEDIA_QUERY, (str(chat_id),))
            data = await cursor.fetchall()
            await cursor.close()
        return await render_template("participants.html", data=data)

    return app


async def serve(app: Quart | None = None) -> None:
    """Serve the viewer with Hypercorn (Quart's ASGI server)."""
    application = app or create_app()
    auth_token = os.environ.get("NGROK_AUTH_TOKEN")
    port = int(os.environ.get("PORT", "5000"))
    if auth_token:
        try:  # optional integration: pyngrok is not a hard dependency
            from pyngrok import ngrok

            ngrok.set_auth_token(auth_token)
            tunnel = ngrok.connect(port, "http")
            print(f"ngrok tunnel: {tunnel.public_url}")
        except Exception as exc:  # pragma: no cover - optional integration
            print(f"ngrok not available: {exc}")
    await application.run_task(host="127.0.0.1", port=port)


def main() -> None:
    """Run the ASGI viewer until interrupted."""
    asyncio.run(serve())


if __name__ == "__main__":
    main()
