"""``/status`` — Python process report (pm2-list style) as a Bot API 10.1 rich message.

The Python process comes FIRST (pid, uptime, restarts, CPU, RSS, user, mode —
the columns ``pm2 list`` shows, plus /proc detail). Host facts (system uptime,
host memory, load, disk, OS) follow as secondary tables. Same layout rules as
the help commands: blank line before a table, compact ``|:---|`` separator, no
raw ``|`` inside a cell. Collection runs in a worker thread.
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


def _short_uptime(seconds: float | None) -> str:
    """pm2 style short uptime, matching ``pm2 list`` output.

    ``pm2 list`` prints seconds below two minutes (screenshot: ``95s``), then
    the single largest unit: ``23m``, ``2h``, ``3d``.
    """
    if not seconds:
        return "—"
    seconds = int(seconds)
    if seconds < 120:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _pm2_uptime_seconds(pm2: dict[str, Any], now_ts: float | None = None) -> float | None:
    """PM2 stores ``pm_uptime`` as an epoch-ms start time on some versions."""
    return systeminfo.pm2_uptime_seconds(pm2.get("pm2_uptime"), now_ts)


def _proc_rows(info: dict[str, Any]) -> list[str]:
    """Columns mirroring ``pm2 list`` for this Python process."""
    pm2 = info.get("pm2") or {}
    rows: list[str] = []
    name = pm2.get("pm2_name") or info.get("pm2_process") or "—"
    ident = pm2.get("pm2_id")
    rows.append(f"| id · nama | `{ident if ident is not None else '—'}` · `{name}` |")
    if pm2.get("pm2_status"):
        rows.append(f"| status (pm2) | `{pm2['pm2_status']}` |")
    rows.append(f"| pid | `{info.get('pid', '—')}` |")
    proc_uptime = info.get("process_uptime")
    rows.append(
        f"| uptime proses | `{_short_uptime(proc_uptime)}` "
        f"(_{systeminfo.human_duration(proc_uptime)}_) |"
    )
    pm2_uptime = _pm2_uptime_seconds(pm2) if pm2 else None
    if pm2_uptime is not None:
        rows.append(
            f"| uptime pm2 | `{_short_uptime(pm2_uptime)}` "
            f"(_{systeminfo.human_duration(pm2_uptime)}_) |"
        )
    if pm2.get("pm2_restarts") is not None:
        rows.append(f"| restarts ↺ | `{pm2['pm2_restarts']}` |")
    cpu_now = info.get("process_cpu_percent_now")
    cpu_avg = info.get("process_cpu_percent")
    cpu_text = (
        f"`{cpu_now:.0f}%` (saat ini) · `{cpu_avg:.1f}%` rata-rata"
        if cpu_now is not None and cpu_avg is not None
        else "—"
    )
    rows.append(f"| cpu | {cpu_text} |")
    rss = (info.get("process_memory") or {}).get("rss") or info.get("process_rss")
    mem_text = f"`{systeminfo.human_bytes(rss)}`"
    if pm2.get("pm2_memory") is not None:
        mem_text += f" · pm2: `{systeminfo.human_bytes(pm2['pm2_memory'])}`"
    rows.append(f"| mem (RSS) | {mem_text} |")
    rows.append(f"| user · mode | `{info.get('process_user', '—')}` · `{pm2.get('pm2_exec_mode', '—')}` |")
    if pm2.get("pm2_watching") is not None:
        watching = "enabled" if pm2["pm2_watching"] else "disabled"
        rows.append(f"| watching | `{watching}` |")
    rows.append(f"| thread | `{info.get('process_threads') or 0}` |")
    hb_age = info.get("heartbeat_age")
    if hb_age is not None:
        rows.append(f"| heartbeat | `{hb_age:.0f}` dtk lalu (event loop) |")
    python_version = info.get("python") or "unknown"
    rows.append(f"| python · SQLite | `{python_version}` · `{info.get('sqlite', 'unknown')}` |")
    started = info.get("process_started_at")
    if started:
        started_text = datetime.datetime.fromtimestamp(started).strftime("%Y-%m-%d %H:%M:%S")
        rows.append(f"| mulai | `{started_text}` |")
    return rows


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
    if proc.get("data") is not None:
        rows.append(_memory_row("Data segment", proc.get("data"), None))
    return rows


def render_status(info: dict[str, Any]) -> str:
    """Build the ``/status`` Markdown from a :func:`systeminfo.collect` dict."""
    load = info.get("load")
    load_text = " · ".join(f"{value:.2f}" for value in load) if load else "—"
    cpu_seconds = info.get("process_cpu_seconds") or 0.0
    cpu_cores = info.get("cpu_count") or 0
    proc_uptime = info.get("process_uptime")
    pm2 = info.get("pm2") or {}

    head = [
        "**🐍 Proses Python bot**",
        "",
        f"`{info.get('hostname', 'unknown')}` · bot v{__version__} · "
        f"uptime `{systeminfo.human_duration(proc_uptime)}`",
        "",
        "| Kolom | Nilai |",
        "|:---|:---|",
    ]
    head.extend(_proc_rows(info))
    if not pm2:
        head.append("| pm2 | tidak terdeteksi (`PM2_PROCESS_NAME` / `pm2 jlist`) |")

    lines = head + [
        "",
        "**🧠 Memori proses (rinci)**",
        "",
        "| Bagian | Nilai |",
        "|:---|:---|",
    ]
    lines.extend(_proc_mem_rows(info))
    lines.append(f"| CPU time | `{cpu_seconds:.1f}` detik (user + kernel) |")

    mem_total = info.get("mem_total")
    mem_available = info.get("mem_available")
    mem_used = None
    if mem_total is not None and mem_available is not None:
        mem_used = max(0, mem_total - mem_available)
    swap_total = info.get("swap_total") or 0
    swap_free = info.get("swap_free") or 0
    lines += [
        "",
        "**📈 Host (sekunder)**",
        "",
        "| Metrik | Nilai |",
        "|:---|:---|",
        f"| Uptime host | `{systeminfo.human_duration(info.get('system_uptime'))}` |",
        _memory_row("Memori terpakai", mem_used, mem_total),
        _memory_row("Memori tersedia", mem_available, mem_total),
        _memory_row("Total RAM", mem_total, None),
        _memory_row("Swap terpakai", max(0, swap_total - swap_free), swap_total or None),
        f"| Load average | `{load_text}` (1 · 5 · 15 menit) |",
        f"| CPU | {info.get('cpu_model', 'unknown')} · `{cpu_cores}` core |",
    ]
    disk = info.get("disk") or {}
    if disk:
        total = disk.get("total") or 0
        used = disk.get("used") or 0
        pct = f"{used / total * 100:.1f}%" if total else "—"
        lines.append(
            f"| Disk | `{systeminfo.human_bytes(used)}` · {pct} dari "
            f"`{systeminfo.human_bytes(total)}` (sisa {systeminfo.human_bytes(disk.get('free'))}) |"
        )
    if info.get("db_size") is not None:
        lines.append(f"| Ukuran database | `{systeminfo.human_bytes(info['db_size'])}` |")
    location = info.get("location") or {}
    if location:
        flag = systeminfo.country_flag(location.get("country_code"))
        place = " · ".join(
            str(part) for part in (location.get("city"), location.get("region"), location.get("country"))
            if part
        ) or "—"
        isp = str(location.get("isp") or "—").replace("|", "/")
        lines.append(
            f"| Lokasi server | {flag + ' ' if flag else ''}`{place.replace('|', '/')}` · {isp} |"
        )
    lines += [
        f"| OS | {info.get('os', 'unknown')} · `{info.get('kernel', 'unknown')}` · "
        f"`{info.get('arch', 'unknown')}` |",
        "",
        "> angka proses berasal dari `/proc/self` (Linux) + `pm2 jlist`; kolom host hanya pelengkap",
    ]
    return "\n".join(lines)


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/status`` — Python process report first, host facts after (rich message)."""
    runtime = get_runtime(context)
    settings = runtime.settings
    message = update.effective_message
    if message is None:
        return
    info = await asyncio.to_thread(
        systeminfo.collect, settings.base_dir, settings.db_path, settings.pm2_process_name
    )
    info["pid"] = os.getpid()
    info["pm2_process"] = settings.pm2_process_name
    info["location"] = await asyncio.to_thread(systeminfo.collect_location)
    from timerbot.heartbeat import heartbeat_age

    info["heartbeat_age"] = heartbeat_age(settings.base_dir)
    info["collected_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    markdown = render_status(info)
    ok, _detail = await send_rich(context, message.chat.id, markdown=markdown)
    if not ok:
        await message.reply_text(markdown)


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/ping`` — reply ``pong`` then edit that message with the elapsed ms."""
    import time

    message = update.effective_message
    if message is None:
        return
    started = time.monotonic()
    sent = await message.reply_text("pong")
    elapsed_ms = (time.monotonic() - started) * 1000.0
    try:
        await sent.edit_text(f"pong — {elapsed_ms:.0f} ms")
    except Exception:
        pass
