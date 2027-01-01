"""Tests for ``/status`` (host + process telemetry, rich message output)."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from timerbot.infrastructure import systeminfo
from timerbot.infrastructure.telegram.handlers import status
from tests.support import BotHarness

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
    "python": "3.10.22",
    "sqlite": "3.51.0",
    "disk": {"total": 20 * 1024**3, "used": 15 * 1024**3, "free": 5 * 1024**3},
    "db_size": 10 * 1024**2,
    "pid": 4321,
    "pm2_process": "timerbot31",
}


class StatusRenderTests(unittest.TestCase):
    def test_full_report_contains_every_section_and_metric(self) -> None:
        markdown = status.render_status(FULL_INFO)
        for heading in (
            "**⏱ Uptime**", "**🧠 Memori proses", "**📈 Memori host**",
            "**⚙️ CPU**", "**💾 Disk**", "**🖥 Sistem**",
        ):
            self.assertIn(heading, markdown)
        self.assertIn("3 jam 3 menit", markdown)  # process uptime
        self.assertIn("12 hari 3 jam", markdown)  # host uptime
        self.assertIn("120 MB", markdown)  # RSS
        self.assertIn("180 MB", markdown)  # peak RSS
        self.assertIn("400 MB", markdown)  # VmSize
        self.assertIn("37.5%", markdown)  # used host memory 3/8 GiB
        self.assertIn("50.0%", markdown)  # swap 1 of 2 GiB used
        self.assertIn("0.50 · 0.25 · 0.10", markdown)  # load average
        self.assertIn("AMD EPYC 7B13", markdown)
        self.assertIn("2.8%", markdown)  # CPU percent
        self.assertIn("0.7%", markdown)  # CPU percent of total cores
        self.assertIn("10 MB", markdown)  # db size
        self.assertIn("`timerbot31`", markdown)  # pm2 name
        self.assertIn("3.10.22", markdown)
        self.assertIn("4321", markdown)  # pid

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
        self.assertGreaterEqual(len(blocks), 6)
        for start_index, block in blocks:
            self.assertEqual(lines[start_index - 1].strip(), "", block[0])
            self.assertRegex(block[1], r"^\|(:-+:?\|)+$")
            columns = block[0].count("|")
            for row in block[1:]:
                self.assertEqual(row.count("|"), columns, row)

    def test_missing_metrics_degrade_gracefully(self) -> None:
        markdown = status.render_status({"hostname": "x"})
        self.assertIn("—", markdown)  # load average unknown
        self.assertIn("tidak tersedia", markdown)  # disk unknown
        self.assertNotIn("None", markdown)

    def test_pm2_row_only_when_configured(self) -> None:
        without = dict(FULL_INFO)
        without.pop("pm2_process")
        self.assertNotIn("| PM2 |", status.render_status(without))
        self.assertIn("| PM2 |", status.render_status(FULL_INFO))


class HumanFormatTests(unittest.TestCase):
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

    def test_collect_returns_real_numbers(self) -> None:
        from pathlib import Path

        info = systeminfo.collect(Path("."), None)
        self.assertGreater(info["cpu_count"], 0)
        self.assertGreater(info["mem_total"], 0)
        self.assertGreaterEqual(info["process_rss"], 0)
        self.assertGreater(info["system_uptime"], 0)


class StatusCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def _run(self) -> tuple[list[dict], object]:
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
        ):
            await status.status(update, context)
        return posted, update.effective_message

    async def test_status_uses_rich_message_with_markdown_tables(self) -> None:
        posted, _message = await self._run()
        self.assertEqual(len(posted), 1)
        markdown = posted[0]["rich_message"]["markdown"]
        self.assertIn("**📊 Status bot & sistem**", markdown)
        self.assertIn("Memori proses", markdown)
        self.assertIn("RSS (sekarang)", markdown)
        self.assertIn("| Metrik |", markdown)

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
        ):
            await status.status(update, context)
        message = update.effective_message
        self.assertEqual(len(message.replies), 1)
        self.assertIn("Status bot & sistem", message.replies[0])


if __name__ == "__main__":
    unittest.main()
