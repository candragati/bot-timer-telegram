"""Tests for the GitHub push webhook (signature, events, notification text)."""
from __future__ import annotations

import hashlib
import hmac
import json
import unittest

from timerbot.domain.github_webhook import (
    format_push_message,
    missing_headers,
    verify_signature,
)
from timerbot.infrastructure.integrations.github_webhook import handle_webhook

SECRET = "s3cr3t"


def _headers(body: bytes, event: str = "push", *, user_agent: str = "GitHub-Hookshot/abc123") -> dict:
    return {
        "User-Agent": user_agent,
        "X-GitHub-Hook-ID": "42",
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": "delivery-1",
        "X-Hub-Signature-256": "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest(),
    }


def _push_payload() -> dict:
    return {
        "ref": "refs/heads/master",
        "before": "1111111aaaa",
        "after": "2222222bbbb",
        "pusher": {"name": "sunda001"},
        "repository": {
            "name": "bot-timer-telegram",
            "html_url": "https://github.com/candragati/bot-timer-telegram",
        },
        "commits": [
            {
                "id": "abcdef1234567",
                "url": "https://github.com/candragati/bot-timer-telegram/commit/abcdef1",
                "message": "fix: timer race\n\nlong body",
                "author": {"name": "Mahessa", "username": "sunda001"},
            },
            {
                "id": "fedcba7654321",
                "url": "https://github.com/candragati/bot-timer-telegram/commit/fedcba7",
                "message": "docs: readme <b>update</b>",
                "author": {"name": "Mahessa", "username": "sunda001"},
            },
        ],
    }


class SignatureTests(unittest.TestCase):
    def test_valid_signature(self) -> None:
        body = b'{"a": 1}'
        signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        self.assertTrue(verify_signature(SECRET, body, signature))

    def test_invalid_signature(self) -> None:
        self.assertFalse(verify_signature(SECRET, b"{}", "sha256=deadbeef"))
        self.assertFalse(verify_signature(SECRET, b"{}", None))
        self.assertFalse(verify_signature("", b"{}", "sha256=deadbeef"))

    def test_missing_headers(self) -> None:
        self.assertEqual(
            missing_headers({"X-GitHub-Event": "push"}),
            ["X-GitHub-Hook-ID", "X-GitHub-Delivery", "X-Hub-Signature-256"],
        )


class PushMessageTests(unittest.TestCase):
    def test_message_contains_repo_branch_and_commits(self) -> None:
        text = format_push_message(_push_payload())
        self.assertIn("bot-timer-telegram", text)
        self.assertIn("<code>master</code>", text)
        self.assertIn("sunda001", text)
        self.assertIn("abcdef1", text)
        self.assertIn("2 new commits", text)
        # commit messages are escaped, never injected as HTML
        self.assertIn("&lt;b&gt;update&lt;/b&gt;", text)
        self.assertNotIn("long body", text)


class HandleWebhookTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.sent: list[str] = []

        async def notify(text: str) -> None:
            self.sent.append(text)

        self.notify = notify

    async def test_push_event_notifies(self) -> None:
        body = json.dumps(_push_payload()).encode()
        status, text = await handle_webhook(_headers(body), body, SECRET, self.notify)
        self.assertEqual((status, text), (200, "success"))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("bot-timer-telegram", self.sent[0])

    async def test_ping_is_acknowledged_without_notification(self) -> None:
        body = b'{"zen": "hi"}'
        status, text = await handle_webhook(
            _headers(body, event="ping"), body, SECRET, self.notify
        )
        self.assertEqual((status, text), (200, "pong"))
        self.assertEqual(self.sent, [])

    async def test_other_events_are_ignored(self) -> None:
        body = b'{"action": "opened"}'
        status, text = await handle_webhook(
            _headers(body, event="issues"), body, SECRET, self.notify
        )
        self.assertEqual((status, text), (200, "ignored event: issues"))
        self.assertEqual(self.sent, [])

    async def test_bad_signature_is_rejected(self) -> None:
        body = b"{}"
        headers = _headers(body)
        headers["X-Hub-Signature-256"] = "sha256=0000"
        status, _ = await handle_webhook(headers, body, SECRET, self.notify)
        self.assertEqual(status, 400)
        self.assertEqual(self.sent, [])

    async def test_missing_secret_is_rejected(self) -> None:
        body = b"{}"
        status, text = await handle_webhook(_headers(body), body, None, self.notify)
        self.assertEqual(status, 400)
        self.assertIn("GITHUB_WEBHOOK_SECRET", text)

    async def test_invalid_user_agent_is_rejected(self) -> None:
        body = b"{}"
        status, _ = await handle_webhook(
            _headers(body, user_agent="curl/8"), body, SECRET, self.notify
        )
        self.assertEqual(status, 400)

    async def test_invalid_json_is_rejected(self) -> None:
        body = b"not-json"
        status, _ = await handle_webhook(_headers(body), body, SECRET, self.notify)
        self.assertEqual(status, 400)
        self.assertEqual(self.sent, [])

    async def test_notification_failure_returns_500(self) -> None:
        async def broken(_text: str) -> None:
            raise RuntimeError("telegram down")

        body = json.dumps(_push_payload()).encode()
        with self.assertLogs(
            "timerbot.infrastructure.integrations.github_webhook", level="ERROR"
        ):
            status, _ = await handle_webhook(_headers(body), body, SECRET, broken)
        self.assertEqual(status, 500)


if __name__ == "__main__":
    unittest.main()
