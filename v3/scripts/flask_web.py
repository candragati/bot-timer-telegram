"""Optional standalone Flask viewer for saved media (legacy ``v3/app.py``).

Run with ``python3 scripts/flask_web.py``. The database is opened read-only
per request, so it is safe to run while the bot is polling. The old hardcoded
ngrok token was removed: set ``NGROK_AUTH_TOKEN`` to expose it through
``flask_ngrok2``. Templates are read from the project ``v3/templates`` folder.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

from flask import Flask, render_template

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = str(_PROJECT_ROOT / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from timerbot.config import BASE_DIR  # noqa: E402

DEFAULT_MEDIA_CHAT_ID = "-1001162202776"
MEDIA_QUERY = (
    "SELECT media_tipe, media_keyword, media_id, thumb_id, image_size FROM media "
    "WHERE CAST(chat_id AS TEXT) = ?"
)


def create_app(db_path: str | Path | None = None, media_chat_id: str | None = None) -> Flask:
    """Create the Flask application bound to ``db_path`` (default: v3/database)."""
    app = Flask(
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

    @app.route("/")
    def media():  # pragma: no cover - template rendering not exercised in tests
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=10)
        try:
            cursor = connection.cursor()
            cursor.execute(MEDIA_QUERY, (str(chat_id),))
            data = cursor.fetchall()
        finally:
            connection.close()
        return render_template("participants.html", data=data)

    return app


def main() -> None:
    """Run the development server, optionally through ngrok when configured."""
    app = create_app()
    auth_token = os.environ.get("NGROK_AUTH_TOKEN")
    if auth_token:
        try:
            from flask_ngrok2 import run_with_ngrok

            run_with_ngrok(app, auth_token=auth_token)
        except ImportError:
            pass
    app.run()


if __name__ == "__main__":
    main()
