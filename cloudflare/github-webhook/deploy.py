#!/usr/bin/env python3
"""Deploy the GitHub-webhook Worker to Cloudflare and manage its secrets.

The Worker itself only reads environment bindings, so no token is ever stored
in this repository:

    GITHUB_WEBHOOK_SECRET  HMAC secret shared with the GitHub webhook
    TELEGRAM_BOT_TOKEN    token of the bot that sends the notification
    TELEGRAM_CHAT_ID      chat/user id that receives the notification

Usage:
    CF credentials are read from $CF_API_TOKEN/$CF_ACCOUNT_ID or from the
    cf-account-skill's references/active.json.

    python3 deploy.py                     # deploy with the current env values
    GITHUB_WEBHOOK_SECRET=... TELEGRAM_CHAT_ID=... python3 deploy.py
    python3 deploy.py --show              # print the Worker URL and bindings
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import urllib.request
from pathlib import Path

WORKER_NAME = "github-webhook-notifier"
SCRIPT_PATH = Path(__file__).resolve().parent / "worker.js"
SKILL_CREDENTIALS = Path(
    "/data/home/.hermes/skills/devops/cf-account-skill/references/active.json"
)


def _cloudflare_credentials() -> tuple[str, str]:
    token = os.environ.get("CF_API_TOKEN")
    account = os.environ.get("CF_ACCOUNT_ID")
    if (not token or not account) and SKILL_CREDENTIALS.exists():
        data = json.loads(SKILL_CREDENTIALS.read_text())
        token = token or data.get("api_token")
        account = account or data.get("account_id")
    if not token or not account:
        sys.exit("CF_API_TOKEN/CF_ACCOUNT_ID missing (or cf-account-skill credentials not found)")
    return token, account


def _request(method: str, url: str, token: str, body: bytes | None = None, headers: dict | None = None):
    request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode() or "{}")


def _ensure_state_kv(token: str, account: str) -> str:
    """Create (once) the KV namespace used by the cron poller; returns its id."""
    base = f"https://api.cloudflare.com/client/v4/accounts/{account}/storage/kv/namespaces"
    listed = _request("GET", base, token)
    for item in listed.get("result", []) or []:
        if item.get("title") == "github-webhook-state":
            return item["id"]
    created = _request("POST", base, token, json.dumps({"title": "github-webhook-state"}).encode(),
                       {"Content-Type": "application/json"})
    return created["result"]["id"]


def _bindings(state_kv_id: str) -> list[dict]:
    values = {
        "GITHUB_WEBHOOK_SECRET": os.environ.get("GITHUB_WEBHOOK_SECRET", ""),
        "TELEGRAM_BOT_TOKEN": os.environ.get("TELEGRAM_BOT_TOKEN", ""),
        "TELEGRAM_CHAT_ID": os.environ.get("TELEGRAM_CHAT_ID", ""),
        "GITHUB_REPOS": os.environ.get("GITHUB_REPOS", "candragati/bot-timer-telegram"),
        "GITHUB_BRANCH": os.environ.get("GITHUB_BRANCH", ""),
    }
    bindings = []
    for name, value in values.items():
        kind = "secret_text" if (value and not name.startswith("GITHUB_")) else "plain_text"
        bindings.append({"type": kind, "name": name, "text": value})
    bindings.append({"type": "kv_namespace", "name": "STATE", "namespace_id": state_kv_id})
    return bindings


def deploy() -> dict:
    token, account = _cloudflare_credentials()
    script = SCRIPT_PATH.read_bytes()
    state_kv_id = _ensure_state_kv(token, account)
    metadata = {
        "main_module": "worker.js",
        "compatibility_date": "2026-01-01",
        "bindings": _bindings(state_kv_id),
    }

    boundary = "----hermes" + secrets.token_hex(12)
    parts: list[bytes] = []
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\n"
            f"Content-Type: application/json\r\n\r\n{json.dumps(metadata)}"
        ).encode()
    )
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"worker.js\"; "
            f"filename=\"worker.js\"\r\nContent-Type: application/javascript+module\r\n\r\n"
        ).encode()
        + script
    )
    body = b"\r\n".join(parts) + f"\r\n--{boundary}--\r\n".encode()

    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/workers/scripts/{WORKER_NAME}"
    result = _request(
        "PUT",
        url,
        token,
        body,
        {"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    if not result.get("success"):
        sys.exit(f"deploy failed: {result.get('errors')}")

    # Cron trigger every minute (the minimum Cloudflare allows): poll the public
    # Atom feed without needing a repo webhook.
    try:
        _request(
            "PUT",
            f"https://api.cloudflare.com/client/v4/accounts/{account}/workers/scripts/{WORKER_NAME}/schedules",
            token,
            json.dumps([{"cron": "* * * * *"}]).encode(),
            {"Content-Type": "application/json"},
        )
    except Exception as exc:  # pragma: no cover - best effort
        print(f"warning: could not set cron schedule: {exc}", file=sys.stderr)

    subdomain = _request(
        "GET",
        f"https://api.cloudflare.com/client/v4/accounts/{account}/workers/subdomain",
        token,
    ).get("result", {}).get("subdomain", "")
    worker_url = f"https://{WORKER_NAME}.{subdomain}.workers.dev" if subdomain else ""
    # Never echo secret values: only their names and whether they are set.
    shown = [
        {"name": binding["name"], "set": bool(binding.get("text"))}
        for binding in metadata["bindings"]
    ]
    print(json.dumps({"worker": WORKER_NAME, "url": worker_url, "bindings": shown}, indent=2))
    return result


def show() -> None:
    token, account = _cloudflare_credentials()
    # Cron trigger every minute (the minimum Cloudflare allows): poll the public
    # Atom feed without needing a repo webhook.
    try:
        _request(
            "PUT",
            f"https://api.cloudflare.com/client/v4/accounts/{account}/workers/scripts/{WORKER_NAME}/schedules",
            token,
            json.dumps([{"cron": "* * * * *"}]).encode(),
            {"Content-Type": "application/json"},
        )
    except Exception as exc:  # pragma: no cover - best effort
        print(f"warning: could not set cron schedule: {exc}", file=sys.stderr)

    subdomain = _request(
        "GET",
        f"https://api.cloudflare.com/client/v4/accounts/{account}/workers/subdomain",
        token,
    ).get("result", {}).get("subdomain", "")
    print(f"https://{WORKER_NAME}.{subdomain}.workers.dev")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show", action="store_true", help="print the Worker URL")
    args = parser.parse_args()
    if args.show:
        show()
    else:
        deploy()


if __name__ == "__main__":
    main()
