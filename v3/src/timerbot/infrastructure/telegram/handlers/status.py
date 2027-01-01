"""``/status`` — host + process report as a Bot API 10.1 rich message.

Groups every fact into Markdown tables (same layout rules as the help
commands: blank line before a table, compact ``|:---|`` separator, no raw
``|`` inside a cell). Values come from :mod:`timerbot.infrastructure.systeminfo`
(``/proc`` on Linux, stdlib fallbacks elsewhere); the collection runs in a
worker thread so a slow filesystem cannot stall polling.
"""
from __future__ import annotations

import asyncio
import datetime
import os
from typing import Any

from telegram import Update
from telegram.ext import ContextTypes

from timerbot import __version__
from timerbot.infrastructure import systeminfo
from timerbot.infrastructure.telegram.rich import send_rich
from timerbot.infrastructure.telegram.runtime import get_runtime


def _memory_row(label: str, value: Any, total: Any, *, suffix: str = "") -> str:
    pct = ""
    if total and value is not None:
        try:
            pct = f" · {float(value) / float(total) * 100:.1f}%"
        except (TypeError, ValueError, ZeroDivisionError):
            pct = ""
    return f"| {label} | `{systeminfo.human_bytes(value)}`{pct}{suffix} |"


def _proc_mem_rows(info: dict[str, Any]) -> list[str]:
    proc = info.get("process_memory") or {}
    rows = [
        _memory_row("RSS (sekarang)", proc.get("rss", info.get("process_rss")), None),
        _memory_row("RSS puncak (HWM)", proc.get("peak"), None),
        _memory_row("Ukuran virtual (VmSize)", proc.get("vms"), None),
    ]
    if proc.get("anon") is not None:
        rows.append(_memory_row("Anon (heap/stack)", proc.get("anon"), None))
    if proc.get("file") is not None:
        rows.append(_memory_row("File pages", proc.get("file"), None))
    if proc.get("shmem") is not None:
        rows.append(_memory_row("Shared mem", proc.get("shmem"), None))
    if proc.get("data") is not None:
        rows.append(_memory_row("Data segment", proc.get("data"), None))
    return rows


def render_status(info: dict[str, Any], *, uptime_seconds: float | None = None) -> str:
    """Build the ``/status`` Markdown from a :func:`systeminfo.collect` dict."""
    load = info.get("load")
    load_text = " · ".join(f"{value:.2f}" for value in load) if load else "—"
    threads = info.get("process_threads") or 0
    cpu_seconds = info.get("process_cpu_seconds") or 0.0
    cpu_percent = info.get("process_cpu_percent") or 0.0
    cpu_percent_now = info.get("process_cpu_percent_now")
    cpu_cores = info.get("cpu_count") or 0
    cpu_pct_total = (cpu_percent / cpu_cores) if cpu_cores else 0.0
    cpu_now_total = ((cpu_percent_now or 0.0) / cpu_cores) if cpu_cores else 0.0
    python_version = info.get("python") or "unknown"
    sqlite_version = info.get("sqlite") or "unknown"
    pid_text = info.get("pid") if info.get("pid") is not None else "—"

    lines: list[str] = [
        "**📊 Status bot & sistem**",
        "",
        f"`{info.get('hostname', 'unknown')}` · bot v{__version__} · "
        f"online sejak {systeminfo.human_duration(info.get('process_uptime'))} yang lalu",
        "",
        "**⏱ Uptime**",
        "",
        "| Metrik | Nilai |",
        "|:---|:---|",
        f"| Proses bot | `{systeminfo.human_duration(info.get('process_uptime'))}` |",
        f"| Host | `{systeminfo.human_duration(info.get('system_uptime'))}` |",
        f"| Python | `{python_version}` · SQLite `{sqlite_version}` |",
        f"| PID | `{pid_text}` · {threads} thread |",
        "",
        "**🧠 Memori proses (seperti `pm2 show`)**",
        "",
        "| Bagian | Nilai |",
        "|:---|:---|",
    ]
    lines.extend(_proc_mem_rows(info))

    mem_total = info.get("mem_total")
    mem_available = info.get("mem_available")
    mem_used = None
    if mem_total is not None and mem_available is not None:
        mem_used = max(0, mem_total - mem_available)
    swap_total = info.get("swap_total") or 0
    swap_free = info.get("swap_free") or 0
    lines += [
        "",
        "**📈 Memori host**",
        "",
        "| Bagian | Nilai |",
        "|:---|:---|",
        _memory_row("Terpakai", mem_used, mem_total),
        _memory_row("Tersedia", mem_available, mem_total),
        _memory_row("Total", mem_total, None),
        _memory_row("Swap terpakai", max(0, swap_total - swap_free), swap_total or None),
        "",
        "**⚙️ CPU**",
        "",
        "| Metrik | Nilai |",
        "|:---|:---|",
        f"| Model | {info.get('cpu_model', 'unknown')} |",
        f"| Core | `{cpu_cores}` |",
        f"| Load average | `{load_text}` (1 · 5 · 15 menit) |",
        f"| CPU proses (saat ini) | `{cpu_percent_now:.1f}%` dari 1 core (`{cpu_now_total:.1f}%` total) |"
        if cpu_percent_now is not None
        else "| CPU proses (saat ini) | tidak tersedia |",
        f"| CPU proses (rata-rata sejak start) | `{cpu_percent:.1f}%` dari 1 core (`{cpu_pct_total:.1f}%` total) |",
        f"| CPU time | `{cpu_seconds:.1f}` detik (user + kernel) |",
        "",
        "**💾 Disk**",
        "",
        "| Metrik | Nilai |",
        "|:---|:---|",
    ]
    disk = info.get("disk") or {}
    if disk:
        total = disk.get("total") or 0
        used = disk.get("used") or 0
        lines.append(
            f"| Terpakai | `{systeminfo.human_bytes(used)}` · "
            f"{used / total * 100:.1f}% dari `{systeminfo.human_bytes(total)}` |"
        )
        lines.append(f"| Sisa | `{systeminfo.human_bytes(disk.get('free'))}` |")
    else:
        lines.append("| Disk | tidak tersedia |")
    if info.get("db_size") is not None:
        lines.append(f"| Ukuran database | `{systeminfo.human_bytes(info['db_size'])}` |")

    lines += [
        "",
        "**🖥 Sistem**",
        "",
        "| Metrik | Nilai |",
        "|:---|:---|",
        f"| OS | {info.get('os', 'unknown')} |",
        f"| Kernel | `{info.get('kernel', 'unknown')}` |",
        f"| Arsitektur | `{info.get('arch', 'unknown')}` |",
    ]
    if info.get("pm2_process"):
        lines.append(f"| PM2 | `{info['pm2_process']}` |")

    lines += [
        "",
        "> statistik proses diambil dari `/proc/self` (Linux); angka hanya untuk proses bot ini",
    ]
    return "\n".join(lines)


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/status`` — uptime + full host/process spec report (rich message)."""
    runtime = get_runtime(context)
    settings = runtime.settings
    message = update.effective_message
    if message is None:
        return
    settings_payload = {
        "base_dir": settings.base_dir,
        "db_path": settings.db_path,
    }
    info = await asyncio.to_thread(
        systeminfo.collect, settings_payload["base_dir"], settings_payload["db_path"]
    )
    info["pid"] = os.getpid()
    info["pm2_process"] = settings.pm2_process_name
    info["collected_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    markdown = render_status(info)
    ok, _detail = await send_rich(context, message.chat.id, markdown=markdown)
    if not ok:
        await message.reply_text(markdown)
