"""Tests for ``/status``: Python-process report first (pm2-list style), host after."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from timerbot.infrastructure import systeminfo
from timerbot.infrastructure.telegram.handlers import status
from tests.support import BotHarness

LOCATION = {
    "ip": "203.0.113.7",
    "country": "Singapore",
    "country_code": "SG",
    "city": "Singapore",
    "region": "Singapore",
    "isp": "Example ISP",
}

FULL_INFO = {
    "hostname": "srv-01",
    "os": "Debian GNU/Linux 13 (trixie)",
    "kernel": "6.18.0-x",
    "arch": "x86_64",
    "cpu_model": "AMD EPYC 7B13",
    "cpu_count": 4,
    "load": (0.5, 0.25, 0.1),
    "mem_total": 8 * 1024**3,
    "mem_available": 5 * 1024**3,
    "swap_total": 2 * 1024**3,
    "swap_free": 1 * 1024**3,
    "system_uptime": 12 * 86400 + 3 * 3600,
    "process_uptime": 3 * 3600 + 180,
    "process_rss": 120 * 1024**2,
    "process_threads": 14,
    "process_user": "candragati",
    "process_started_at": 1767225600.0,
    "process_memory": {
        "rss": 120 * 1024**2,
        "peak": 180 * 1024**2,
        "vms": 400 * 1024**2,
        "anon": 90 * 1024**2,
        "file": 25 * 1024**2,
        "shmem": 1 * 1024**2,
        "data": 95 * 1024**2,
    },
    "process_cpu_seconds": 360.0,
    "process_cpu_percent": 2.8,
    "process_cpu_percent_now": 0.0,
    "python": "3.10.22",
    "sqlite": "3.51.0",
    "disk": {"total": 20 * 1024**3, "used": 15 * 1024**3, "free": 5 * 1024**3},
    "db_size": 10 * 1024**2,
    "pid": 4321,
    "pm2_process": "timerbot31",
    "pm2": {
        "pm2_id": 0,
        "pm2_name": "timerbot31",
        "pm2_status": "online",
        "pm2_restarts": 90,
        "pm2_uptime": 1767225600 * 1000 + 1380 * 1000,
        "pm2_exec_mode": "fork",
        "pm2_watching": False,
        "pm2_memory": 114 * 1024**2,
        "pm2_cpu": 0,
        "pm2_user": "candragati",
    },
}


class StatusRenderTests(unittest.TestCase):
    def test_process_section_comes_before_host_section(self) -> None:
        markdown = status.render_status(FULL_INFO)
        proc_at = markdown.index("**🐍 Proses Python bot**")
        mem_at = markdown.index("**🧠 Memori proses (rinci)**")
        host_at = markdown.index("**📈 Host (sekunder)**")
        self.assertLess(proc_at, mem_at)
        self.assertLess(mem_at, host_at)

    def test_process_table_mirrors_pm2_list_columns(self) -> None:
        markdown = status.render_status(FULL_INFO)
        proc = markdown.split("**🧠 Memori proses (rinci)**")[0]
        self.assertIn("id · nama", proc)
        self.assertIn("`0` · `timerbot31`", proc)
        self.assertIn("`online`", proc)  # status
        self.assertIn("`4321`", proc)  # pid
        self.assertIn("uptime proses", proc)
        self.assertIn("`3h`", proc)  # pm2-style short uptime
        self.assertIn("3 jam 3 menit", proc)
        self.assertIn("restarts ↺", proc)
        self.assertIn("`90`", proc)
        self.assertIn("`0%` (saat ini) · `2.8%` rata-rata", proc)  # cpu
        self.assertIn("`120 MB`", proc)  # RSS
        self.assertIn("pm2: `114 MB`", proc)  # pm2 memory
        self.assertIn("`candragati` · `fork`", proc)  # user · mode
        self.assertIn("`disabled`", proc)  # watching
        self.assertIn("14", proc)  # threads
        self.assertIn("3.10.22", proc)  # python

    def test_full_report_contains_every_section_and_metric(self) -> None:
        markdown = status.render_status(FULL_INFO)
        for heading in (
            "**🐍 Proses Python bot**", "**🧠 Memori proses (rinci)**", "**📈 Host (sekunder)**",
        ):
            self.assertIn(heading, markdown)
        self.assertIn("12 hari 3 jam", markdown)  # host uptime (secondary)
        self.assertIn("180 MB", markdown)  # peak RSS
        self.assertIn("400 MB", markdown)  # VmSize
        self.assertIn("37.5%", markdown)  # used host memory
        self.assertIn("50.0%", markdown)  # swap
        self.assertIn("0.50 · 0.25 · 0.10", markdown)  # load
        self.assertIn("AMD EPYC 7B13", markdown)
        self.assertIn("10 MB", markdown)  # db size

    def test_tables_are_well_formed_for_rich_markdown(self) -> None:
        markdown = status.render_status(FULL_INFO)
        lines = markdown.splitlines()
        blocks: list[tuple[int, list[str]]] = []
        start = None
        current: list[str] = []
        for index, line in enumerate(lines):
            if line.startswith("|"):
                if start is None:
                    start = index
                current.append(line)
            elif current:
                blocks.append((start or 0, current))
                start, current = None, []
        if current:
            blocks.append((start or 0, current))
        self.assertGreaterEqual(len(blocks), 3)
        for start_index, block in blocks:
            self.assertEqual(lines[start_index - 1].strip(), "", block[0])
            self.assertRegex(block[1], r"^\|(:-+:?\|)+$")
            columns = block[0].count("|")
            for row in block[1:]:
                self.assertEqual(row.count("|"), columns, row)

    def test_missing_metrics_degrade_gracefully(self) -> None:
        markdown = status.render_status({"hostname": "x", "pid": 1})
        self.assertIn("—", markdown)
        self.assertNotIn("None", markdown)
        self.assertIn("pm2 | tidak terdeteksi", markdown)

    def test_pm2_absent_is_stated_not_crashed(self) -> None:
        info = dict(FULL_INFO)
        info.pop("pm2")
        markdown = status.render_status(info)
        self.assertIn("tidak terdeteksi", markdown)

    def test_pm2_uptime_accepts_epoch_ms_and_seconds(self) -> None:
        self.assertAlmostEqual(
            systeminfo.pm2_uptime_seconds(1_767_225_600_000, now_ts=1_767_225_600 + 23 * 60),
            23 * 60,
            delta=1,
        )
        self.assertEqual(systeminfo.pm2_uptime_seconds(95, now_ts=0), 95)


class HumanFormatTests(unittest.TestCase):
    def test_render_status_shows_heartbeat_age(self) -> None:
        info = dict(FULL_INFO)
        info["heartbeat_age"] = 2.4
        markdown = status.render_status(info)
        self.assertIn("| heartbeat | `2` dtk lalu (event loop) |", markdown)
        self.assertNotIn("heartbeat", status.render_status(dict(FULL_INFO)))

    def test_country_flag(self) -> None:
        self.assertEqual(systeminfo.country_flag("ID"), "\U0001F1EE\U0001F1E9")
        self.assertEqual(systeminfo.country_flag("sg"), "\U0001F1F8\U0001F1EC")
        self.assertEqual(systeminfo.country_flag(""), "")
        self.assertEqual(systeminfo.country_flag("XXX"), "")

    def test_render_status_shows_location_and_flag(self) -> None:
        info = dict(FULL_INFO)
        info["location"] = LOCATION
        markdown = status.render_status(info)
        self.assertIn("Lokasi server", markdown)
        self.assertIn("\U0001F1F8\U0001F1EC `Singapore", markdown)
        self.assertNotIn("203.0.113.7", markdown)
        self.assertIn("Example ISP", markdown)

    def test_human_bytes(self) -> None:
        self.assertEqual(systeminfo.human_bytes(0), "0 B")
        self.assertEqual(systeminfo.human_bytes(1024), "1 KB")
        self.assertEqual(systeminfo.human_bytes(1536), "1.5 KB")
        self.assertEqual(systeminfo.human_bytes(5 * 1024**3), "5 GB")
        self.assertEqual(systeminfo.human_bytes(None), "—")

    def test_human_duration(self) -> None:
        self.assertEqual(systeminfo.human_duration(45), "45 detik")
        self.assertEqual(systeminfo.human_duration(125), "2 menit 5 detik")
        self.assertEqual(systeminfo.human_duration(3 * 3600 + 180), "3 jam 3 menit")
        self.assertEqual(systeminfo.human_duration(90061), "1 hari 1 jam 1 menit")
        self.assertEqual(systeminfo.human_duration(None), "—")

    def test_short_uptime_pm2_style(self) -> None:
        self.assertEqual(status._short_uptime(95), "95s")
        self.assertEqual(status._short_uptime(23 * 60), "23m")
        self.assertEqual(status._short_uptime(2 * 3600), "2h")
        self.assertEqual(status._short_uptime(3 * 86400), "3d")
        self.assertEqual(status._short_uptime(None), "—")

    def test_collect_returns_real_process_numbers(self) -> None:
        from pathlib import Path

        info = systeminfo.collect(Path("."), None, include_pm2=False)
        self.assertGreater(info["cpu_count"], 0)
        self.assertGreater(info["mem_total"], 0)
        self.assertGreater(info["process_rss"], 0)
        self.assertGreater(info["system_uptime"], 0)
        self.assertGreater(info["process_uptime"], 0)
        self.assertNotIn("pm2", info)

    def test_pm2_facts_flatten_jlist_entry(self) -> None:
        entry = {
            "pm_id": 0, "name": "timerbot31",
            "pm2_env": {
                "status": "online", "restart_time": 90, "pm_uptime": 1767225600000,
                "exec_mode": "fork", "watch": False, "username": "candragati",
            },
            "monit": {"memory": 80 * 1024 * 1024, "cpu": 1},
        }
        facts = systeminfo.pm2_facts(entry)
        self.assertEqual(facts["pm2_name"], "timerbot31")
        self.assertEqual(facts["pm2_status"], "online")
        self.assertEqual(facts["pm2_restarts"], 90)
        self.assertEqual(facts["pm2_memory"], 80 * 1024 * 1024)
        self.assertEqual(facts["pm2_user"], "candragati")

    def test_pm2_entry_matches_by_name(self) -> None:
        entries = [{"name": "other"}, {"name": "timerbot31", "pm_id": 0}]
        self.assertEqual(systeminfo.pm2_entry(entries, "timerbot31")["name"], "timerbot31")
        self.assertIsNone(systeminfo.pm2_entry(entries, "missing"))
        self.assertEqual(systeminfo.pm2_entry(entries, None)["name"], "other")


class StatusCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_status_uses_rich_message_with_process_first(self) -> None:
        posted: list[dict] = []

        class FakeResponse:
            def json(self):
                return {"ok": True, "result": {"message_id": 1}}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                posted.append(json)
                return FakeResponse()

        update, context = self.h.invoke("/status")
        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ), patch.object(systeminfo, "pm2_query", return_value=[]), \
             patch.object(systeminfo, "collect_location", return_value=LOCATION):
            await status.status(update, context)
        self.assertEqual(len(posted), 1)
        markdown = posted[0]["rich_message"]["markdown"]
        self.assertTrue(markdown.startswith("**🐍 Proses Python bot**"))
        self.assertIn("id · nama", markdown)
        self.assertIn("Memori proses (rinci)", markdown)

    async def test_status_falls_back_to_plain_reply_when_rich_rejected(self) -> None:
        update, context = self.h.invoke("/status")

        class FakeResponse:
            def json(self):
                return {"ok": False, "description": "Bad Request: rich_message invalid"}

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, json=None):
                return FakeResponse()

        with patch(
            "timerbot.infrastructure.telegram.rich.httpx.AsyncClient",
            return_value=FakeClient(),
        ), patch.object(systeminfo, "pm2_query", return_value=[]), \
             patch.object(systeminfo, "collect_location", return_value=LOCATION):
            await status.status(update, context)
        message = update.effective_message
        self.assertEqual(len(message.replies), 1)
        self.assertIn("Proses Python bot", message.replies[0])


if __name__ == "__main__":
    unittest.main()
