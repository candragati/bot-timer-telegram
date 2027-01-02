"""Tests for the heartbeat + kandang_sarbot watchdog (pm2 mode, reports)."""
from __future__ import annotations

import asyncio
import importlib.util
import os
import time
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from timerbot import heartbeat
from timerbot.config import Settings

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "kandang_sarbot.py"


def _load_kandang():
    spec = importlib.util.spec_from_file_location("kandang_sarbot", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["kandang_sarbot"] = module
    spec.loader.exec_module(module)
    return module


kandang = _load_kandang()


class HeartbeatTests(unittest.TestCase):
    def test_write_and_age(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertIsNone(heartbeat.heartbeat_age(base))
            heartbeat.write_heartbeat(base)
            age = heartbeat.heartbeat_age(base)
            self.assertIsNotNone(age)
            self.assertLess(age, 5.0)
            self.assertEqual((base / heartbeat.HEARTBEAT_FILENAME).name, "timerbot.heartbeat")

    def test_kandang_reads_the_same_heartbeat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(token="1:T", base_dir=base, bot_chat_id=1)
            heartbeat.write_heartbeat(base)
            age = kandang.heartbeat_age(settings)
            self.assertIsNotNone(age)
            self.assertLess(age, 5.0)


class ReportTests(unittest.TestCase):
    def test_pm2_health(self) -> None:
        self.assertEqual(kandang.pm2_health("online", 5.0, 90.0), "alive")
        self.assertEqual(kandang.pm2_health("online", 120.0, 90.0), "stuck")
        self.assertEqual(kandang.pm2_health("online", None, 90.0), "alive")
        self.assertEqual(kandang.pm2_health("errored", 1.0, 90.0), "dead")
        self.assertEqual(kandang.pm2_health("stopped", None, 90.0), "dead")

    def test_format_report_contains_reason_and_escapes_html(self) -> None:
        text = kandang.format_report(
            "🔴 timerbot31 mati",
            status="errored",
            exit_code=-9,
            restarts=4,
            uptime=125.0,
            hb_age=30.0,
            log_tail="Traceback <module> & boom",
        )
        self.assertIn("timerbot31 mati", text)
        self.assertIn("<code>errored</code>", text)
        self.assertIn("<code>-9</code> (SIGKILL)", text)
        self.assertIn("restarts: <code>4</code>", text)
        self.assertIn("uptime terakhir: <code>2 mnt</code>", text)
        self.assertIn("heartbeat: <code>30 dtk lalu</code>", text)
        self.assertIn("&lt;module&gt; &amp; boom", text)
        self.assertIn("<pre>", text)

    def test_tail_text_reads_last_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bot.log"
            path.write_text("\n".join(f"line {i}" for i in range(50)), encoding="utf-8")
            tail = kandang.tail_text(path, max_lines=3)
            self.assertEqual(tail.splitlines(), ["line 47", "line 48", "line 49"])
        self.assertEqual(kandang.tail_text(None), "")
        self.assertEqual(kandang.tail_text("/nonexistent/x.log"), "")


class MonitorPm2Tests(unittest.IsolatedAsyncioTestCase):
    async def test_dead_bot_reports_reason_restarts_and_confirms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(
                token="1:T", base_dir=base, bot_chat_id=42, pm2_process_name="timerbot31"
            )
            dead_entry = {
                "pm2_env": {
                    "name": "timerbot31",
                    "status": "errored",
                    "exit_code": 1,
                    "restart_time": 7,
                    "pm_uptime": 0,
                    "pm_err_log_path": str(base / "err.log"),
                }
            }
            alive_entry = {
                "pm2_env": {"name": "timerbot31", "status": "online", "exit_code": 0}
            }
            (base / "err.log").write_text(
                "telegram.error.TimedOut: Timed out\n", encoding="utf-8"
            )
            calls: list[list[dict]] = [
                [dead_entry],          # first poll: dead
                [alive_entry],         # after restart: online
                [alive_entry],         # next loop
            ]
            messages: list[tuple[str, bool]] = []
            restarts: list[str] = []

            async def fake_jlist(_settings):
                return calls.pop(0) if calls else [alive_entry]

            async def fake_restart(_settings, name):
                restarts.append(name)

            async def fake_send(_settings, message, *, html_mode=False):
                messages.append((message, html_mode))

            with patch.object(kandang, "_pm2_jlist", fake_jlist), \
                 patch.object(kandang, "_pm2_restart", fake_restart), \
                 patch.object(kandang, "send_telegram_message", fake_send), \
                 patch.object(kandang, "CHECK_INTERVAL", 0.01), \
                 patch.object(kandang, "RESTART_SETTLE_SECONDS", 0.01), \
                 patch.object(kandang, "DEAD_GRACE_SECONDS", 0.0):
                task = asyncio.create_task(kandang.monitor_pm2(settings, "timerbot31"))
                await asyncio.sleep(0.1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            self.assertEqual(restarts, ["timerbot31"])
            self.assertEqual(len(messages), 2)
            report, html_mode = messages[0]
            self.assertTrue(html_mode)
            self.assertIn("timerbot31 mati", report)
            self.assertIn("<code>errored</code>", report)
            self.assertIn("restarts: <code>7</code>", report)
            self.assertIn("TimedOut", report)
            self.assertIn("online lagi setelah restart", messages[1][0])


class StillErroredTests(unittest.IsolatedAsyncioTestCase):
    async def test_still_errored_after_restart_shows_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "err.log").write_text("telegram.error.Conflict: terminated\n", encoding="utf-8")
            settings = Settings(token="1:T", base_dir=base, bot_chat_id=42,
                                pm2_process_name="timerbot31")
            dead = {"pm2_env": {"name": "timerbot31", "status": "errored", "exit_code": 1,
                                "restart_time": 12, "pm_err_log_path": str(base / "err.log")}}
            messages: list[str] = []

            async def fake_jlist(_settings):
                return [dead]

            async def fake_restart(_settings, name):
                return None

            async def fake_send(_settings, message, *, html_mode=False):
                messages.append(message)

            with patch.object(kandang, "_pm2_jlist", fake_jlist), \
                 patch.object(kandang, "_pm2_restart", fake_restart), \
                 patch.object(kandang, "send_telegram_message", fake_send), \
                 patch.object(kandang, "CHECK_INTERVAL", 0.01), \
                 patch.object(kandang, "RESTART_SETTLE_SECONDS", 0.01), \
                 patch.object(kandang, "DEAD_GRACE_SECONDS", 0.0), \
                 patch.object(kandang, "ONLINE_WAIT_SECONDS", 0.0):
                task = asyncio.create_task(kandang.monitor_pm2(settings, "timerbot31"))
                await asyncio.sleep(0.05)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            self.assertTrue(any("masih errored setelah restart" in m for m in messages))
            still = next(m for m in messages if "masih errored setelah restart" in m)
            self.assertIn("exit: <code>1</code>", still)
            self.assertIn("Conflict", still)

class DeadGraceTests(unittest.IsolatedAsyncioTestCase):
    async def test_dead_within_grace_only_reports_no_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(
                token="1:T", base_dir=base, bot_chat_id=42, pm2_process_name="timerbot31"
            )
            dead_entry = {"pm2_env": {"name": "timerbot31", "status": "errored",
                                      "exit_code": 1, "restart_time": 3}}
            messages: list[str] = []
            restarts: list[str] = []

            async def fake_jlist(_settings):
                return [dead_entry]

            async def fake_restart(_settings, name):
                restarts.append(name)

            async def fake_send(_settings, message, *, html_mode=False):
                messages.append(message)

            with patch.object(kandang, "_pm2_jlist", fake_jlist), \
                 patch.object(kandang, "_pm2_restart", fake_restart), \
                 patch.object(kandang, "send_telegram_message", fake_send), \
                 patch.object(kandang, "CHECK_INTERVAL", 0.01), \
                 patch.object(kandang, "DEAD_GRACE_SECONDS", 600.0):
                task = asyncio.create_task(kandang.monitor_pm2(settings, "timerbot31"))
                await asyncio.sleep(0.08)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            self.assertEqual(restarts, [])
            self.assertEqual(len(messages), 1)
            self.assertIn("timerbot31 mati", messages[0])

    async def test_stuck_restarts_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "timerbot.heartbeat").write_text("x", encoding="utf-8")
            old = time.time() - 300
            os.utime(base / "timerbot.heartbeat", (old, old))
            settings = Settings(
                token="1:T", base_dir=base, bot_chat_id=42, pm2_process_name="timerbot31"
            )
            stuck_entry = {"pm2_env": {"name": "timerbot31", "status": "online",
                                       "exit_code": 0, "restart_time": 3}}
            alive_entry = {"pm2_env": {"name": "timerbot31", "status": "online",
                                       "exit_code": 0, "restart_time": 4}}
            polls = [[stuck_entry], [alive_entry], [alive_entry]]
            messages: list[str] = []
            restarts: list[str] = []

            async def fake_jlist(_settings):
                return polls.pop(0) if polls else [alive_entry]

            async def fake_restart(_settings, name):
                restarts.append(name)
                now = time.time()
                os.utime(base / "timerbot.heartbeat", (now, now))

            async def fake_send(_settings, message, *, html_mode=False):
                messages.append(message)

            with patch.object(kandang, "_pm2_jlist", fake_jlist), \
                 patch.object(kandang, "_pm2_restart", fake_restart), \
                 patch.object(kandang, "send_telegram_message", fake_send), \
                 patch.object(kandang, "CHECK_INTERVAL", 0.01), \
                 patch.object(kandang, "RESTART_SETTLE_SECONDS", 0.01), \
                 patch.object(kandang, "STUCK_TIMEOUT", 90.0):
                task = asyncio.create_task(kandang.monitor_pm2(settings, "timerbot31"))
                await asyncio.sleep(0.1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            self.assertEqual(restarts, ["timerbot31"])
            self.assertTrue(any("STUCK" in m for m in messages))
            self.assertTrue(any("online lagi setelah restart" in m for m in messages))

class CrashDetectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_restart_counter_bump_reports_crash_with_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(
                token="1:T", base_dir=base, bot_chat_id=42, pm2_process_name="timerbot31"
            )
            (base / "err.log").write_text("telegram.error.TimedOut: Timed out\n", encoding="utf-8")
            first = {"pm2_env": {"name": "timerbot31", "status": "online", "restart_time": 5,
                                 "exit_code": 0, "pm_err_log_path": str(base / "err.log")}}
            crashed = {"pm2_env": {"name": "timerbot31", "status": "online", "restart_time": 6,
                                   "exit_code": 1, "pm_err_log_path": str(base / "err.log")}}
            polls = [[first], [crashed], [crashed]]
            messages: list[str] = []

            async def fake_jlist(_settings):
                return polls.pop(0) if polls else [crashed]

            async def fake_send(_settings, message, *, html_mode=False):
                messages.append(message)

            with patch.object(kandang, "_pm2_jlist", fake_jlist), \
                 patch.object(kandang, "send_telegram_message", fake_send), \
                 patch.object(kandang, "CHECK_INTERVAL", 0.01):
                task = asyncio.create_task(kandang.monitor_pm2(settings, "timerbot31"))
                await asyncio.sleep(0.06)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            self.assertEqual(len(messages), 1)
            self.assertIn("timerbot31 crash", messages[0])
            self.assertIn("exit: <code>1</code>", messages[0])
            self.assertIn("TimedOut", messages[0])

class TakeoverTests(unittest.IsolatedAsyncioTestCase):
    async def test_takeover_answers_status_error_ping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(token="1:T", base_dir=base, bot_chat_id=42,
                                pm2_process_name="timerbot31", sudo_ids=frozenset({42}))
            entry = {"pm2_env": {"name": "timerbot31", "status": "errored",
                                 "exit_code": 1, "restart_time": 9,
                                 "pm_err_log_path": str(base / "err.log")}}
            (base / "err.log").write_text("Traceback: boom\n", encoding="utf-8")

            updates = [
                {"update_id": 10, "message": {"text": "/ping", "chat": {"id": 42}, "message_id": 1, "from": {"id": 42}}},
                {"update_id": 11, "message": {"text": "/status", "chat": {"id": 42}, "message_id": 2, "from": {"id": 42}}},
                {"update_id": 12, "message": {"text": "/error", "chat": {"id": 42}, "message_id": 3, "from": {"id": 42}}},
                {"update_id": 13, "message": {"text": "hello", "chat": {"id": 42}, "message_id": 4, "from": {"id": 42}}},
                {"update_id": 14, "message": {"text": "/rqotd", "chat": {"id": 42}, "message_id": 5, "from": {"id": 42}}},
            ]
            sent: list[dict] = []
            stop = asyncio.Event()
            calls = {"get": 0}

            async def fake_tg_call(_settings, method, payload, timeout=40.0):
                if method == "getUpdates":
                    calls["get"] += 1
                    if calls["get"] == 1:
                        return {"ok": True, "result": updates}
                    stop.set()
                    return {"ok": True, "result": []}
                if method == "sendMessage":
                    sent.append(payload)
                return {"ok": True}

            async def fake_jlist(_settings):
                return [entry]

            with patch.object(kandang, "_tg_call", fake_tg_call), \
                 patch.object(kandang, "_pm2_jlist", fake_jlist):
                await asyncio.wait_for(kandang.takeover_loop(settings, "timerbot31", stop), 5)

            self.assertEqual(len(sent), 4)
            self.assertIn("pong — sarbot takeover", sent[0]["text"])
            self.assertIn("/rqotd", sent[3]["text"])
            self.assertIn("sedang error", sent[3]["text"])
            self.assertIn("admin akan segera memperbaiki", sent[3]["text"])
            self.assertNotIn("Detail:", sent[3]["text"])
            self.assertNotIn("restarts", sent[3]["text"])
            self.assertNotIn("/restart_pull", sent[3]["text"])
            self.assertIn("timerbot31 mati — sarbot takeover", sent[1]["text"])
            self.assertIn("error log", sent[2]["text"])
            self.assertIn("Traceback: boom", sent[2]["text"])
            self.assertEqual(sent[0]["chat_id"], 42)

class TakeoverSudoGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_takeover_non_sudo_status_gets_minimal_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(token="1:T", base_dir=base, bot_chat_id=42,
                                pm2_process_name="timerbot31", sudo_ids=frozenset({42}))
            entry = {"pm2_env": {"name": "timerbot31", "status": "errored", "exit_code": 1}}
            updates = [
                {"update_id": 30, "message": {"text": "/status", "chat": {"id": 99}, "message_id": 1, "from": {"id": 99}}},
                {"update_id": 31, "message": {"text": "/restart_pull", "chat": {"id": 99}, "message_id": 2, "from": {"id": 99}}},
            ]
            sent: list[dict] = []
            stop = asyncio.Event()
            polls = {"n": 0}

            async def fake_tg_call(_settings, method, payload, timeout=40.0):
                if method == "getUpdates":
                    polls["n"] += 1
                    if polls["n"] == 1:
                        return {"ok": True, "result": updates}
                    stop.set()
                    return {"ok": True, "result": []}
                sent.append(payload)
                return {"ok": True}

            async def fake_jlist(_settings):
                return [entry]

            with patch.object(kandang, "_tg_call", fake_tg_call), \
                 patch.object(kandang, "_pm2_jlist", fake_jlist):
                await asyncio.wait_for(kandang.takeover_loop(settings, "timerbot31", stop), 5)

            self.assertEqual(len(sent), 2)
            for message in sent:
                self.assertIn("sedang error", message["text"])
                self.assertIn("admin akan segera memperbaiki", message["text"])
                self.assertNotIn("error log", message["text"])
                self.assertNotIn("exit:", message["text"])

class PullBranchTests(unittest.IsolatedAsyncioTestCase):
    async def test_pull_branch_prefers_checked_out_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(token="1:T", base_dir=Path(tmp), bot_chat_id=42,
                                git_branch="master")

            async def fake_git(_settings, *args):
                if args[:2] == ("rev-parse", "--abbrev-ref"):
                    return 0, "refactor/solid-async-ptb"
                return 0, ""

            with patch.object(kandang, "_run_git", fake_git):
                self.assertEqual(await kandang.pull_branch(settings), "refactor/solid-async-ptb")

    async def test_pull_branch_falls_back_to_git_branch_when_detached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(token="1:T", base_dir=Path(tmp), bot_chat_id=42,
                                git_branch="master")

            async def fake_git(_settings, *args):
                if args[:2] == ("rev-parse", "--abbrev-ref"):
                    return 0, "HEAD"
                return 1, ""

            with patch.object(kandang, "_run_git", fake_git):
                self.assertEqual(await kandang.pull_branch(settings), "master")

    async def test_git_pull_text_pulls_current_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(token="1:T", base_dir=Path(tmp), bot_chat_id=42,
                                git_branch="master")
            calls: list[tuple[str, ...]] = []

            async def fake_git(_settings, *args):
                calls.append(args)
                if args[:2] == ("rev-parse", "--abbrev-ref"):
                    return 0, "refactor/solid-async-ptb"
                return 0, "Already up to date."

            with patch.object(kandang, "_run_git", fake_git):
                text = await kandang._git_pull_text(settings)
            self.assertEqual(calls[-1], ("pull", "origin", "refactor/solid-async-ptb"))
            self.assertIn("branch refactor/solid-async-ptb", text)
            self.assertIn("Already up to date.", text)

class TakeoverRestartPullTests(unittest.IsolatedAsyncioTestCase):
    async def test_takeover_restart_pull_runs_git_pull_and_pm2_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = Settings(token="1:T", base_dir=base, bot_chat_id=42,
                                pm2_process_name="timerbot31", sudo_ids=frozenset({42}))
            updates = [
                {"update_id": 20, "message": {"text": "/restart_pull", "chat": {"id": 42}, "message_id": 5, "from": {"id": 42}}},
            ]
            sent: list[dict] = []
            restarts: list[str] = []
            control: dict = {}
            stop = asyncio.Event()
            polls = {"n": 0}

            async def fake_tg_call(_settings, method, payload, timeout=40.0):
                if method == "getUpdates":
                    polls["n"] += 1
                    if polls["n"] == 1:
                        return {"ok": True, "result": updates}
                    stop.set()
                    return {"ok": True, "result": []}
                sent.append(payload)
                return {"ok": True}

            state = {"online": False}

            async def fake_restart(_settings, name):
                restarts.append(name)
                state["online"] = True

            async def fake_jlist(_settings):
                status = "online" if state["online"] else "errored"
                return [{"pm2_env": {"name": "timerbot31", "status": status}}]

            async def fake_pull(_settings):
                return "Already up to date."

            with patch.object(kandang, "_tg_call", fake_tg_call), \
                 patch.object(kandang, "_pm2_restart", fake_restart), \
                 patch.object(kandang, "_pm2_jlist", fake_jlist), \
                 patch.object(kandang, "_git_pull_text", fake_pull), \
                 patch.object(kandang, "RESTART_SETTLE_SECONDS", 0.01), \
                 patch.object(kandang, "ONLINE_WAIT_SECONDS", 0.0):
                await asyncio.wait_for(
                    kandang.takeover_loop(settings, "timerbot31", stop, control), 5
                )

            self.assertEqual(restarts, ["timerbot31"])
            self.assertEqual(len(sent), 2)
            self.assertIn("git pull + restart", sent[0]["text"])
            self.assertIn("online lagi", sent[1]["text"])
            self.assertIn("Already up to date.", sent[1]["text"])
            self.assertGreater(control["restart_requested_at"], 0)

if __name__ == "__main__":
    unittest.main()
