"""GitHub push-webhook helpers (ported from Streamer-tele's stream_routes.py).

Pure functions only: header validation, HMAC-SHA256 signature verification and
the HTML notification text for a ``push`` event. The HTTP route and Telegram
sending live in :mod:`timerbot.infrastructure.integrations.github_webhook`.
"""
from __future__ import annotations

import hashlib
import hmac
import html
from collections import defaultdict
from typing import Any, Mapping

REQUIRED_HEADERS = (
    "X-GitHub-Hook-ID",
    "X-GitHub-Event",
    "X-GitHub-Delivery",
    "X-Hub-Signature-256",
)


def missing_headers(headers: Mapping[str, str]) -> list[str]:
    """Return the required GitHub headers absent from ``headers`` (case-insensitive)."""
    lowered = {key.lower() for key in headers}
    return [name for name in REQUIRED_HEADERS if name.lower() not in lowered]


def is_github_user_agent(user_agent: str | None) -> bool:
    """GitHub sends ``GitHub-Hookshot/<id>`` as User-Agent."""
    return bool(user_agent) and str(user_agent).startswith("GitHub-Hookshot/")


def verify_signature(secret: str, body: bytes, signature: str | None) -> bool:
    """Constant-time check of ``X-Hub-Signature-256`` (``sha256=<hex>``)."""
    if not signature or not secret:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def _href(url: str, text: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(text)}</a>'


def format_push_message(payload: dict[str, Any]) -> str:
    """Build the Telegram HTML message for a GitHub ``push`` payload."""
    repo = payload.get("repository", {}) or {}
    repo_name = str(repo.get("name") or "")
    repo_url = str(repo.get("html_url") or "")
    branch = str(payload.get("ref") or "").split("/")[-1]
    after = str(payload.get("after") or "")
    before = str(payload.get("before") or "")
    commits = payload.get("commits") or []
    commit_count = len(commits)
    pusher = str((payload.get("pusher") or {}).get("name") or "")

    compare = f"{repo_url}/compare/{before[:7]}...{after[:7]}"
    header = (
        f"🔨 {_href(compare, f'{commit_count} new commit' + ('s' if commit_count > 1 else ''))}"
        f" to {_href(repo_url, repo_name)}\n"
        f"<b>📁 Branch:</b> <code>{html.escape(branch)}</code>\n"
        f"<b>👤 Pushed by</b> {_href(f'https://github.com/{pusher}', pusher)}\n\n"
    )

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for commit in commits:
        try:
            author = commit.get("author") or {}
            grouped[str(author.get("username") or "")].append(
                {
                    "url": str(commit.get("url") or ""),
                    "id": str(commit.get("id") or "")[:7],
                    "message": str(commit.get("message") or "").split("\n")[0],
                    "name": str(author.get("name") or author.get("username") or ""),
                }
            )
        except (AttributeError, TypeError):
            continue

    blocks: list[str] = []
    for username, items in grouped.items():
        name = items[0]["name"] or username
        lines = [f"• <b>{_href(f'https://github.com/{username}', name)}</b>"]
        for item in items:
            lines.append(
                f"  {_href(item['url'], item['id'])}: <code>{html.escape(item['message'])}</code>"
            )
        blocks.append("\n".join(lines) + "\n")
    return header + "\n".join(blocks)
