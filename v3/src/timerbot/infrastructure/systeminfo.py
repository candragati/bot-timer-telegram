"""Host / process telemetry for the ``/status`` command.

Everything here reads the kernel's ``/proc`` pseudo-files (Linux) and falls
back to stdlib calls where a file is missing, so the bot still reports
something useful on macOS/Windows dev boxes. Functions are synchronous and
cheap; handlers call :func:`collect` through ``asyncio.to_thread``.
"""
from __future__ import annotations

import datetime
import json
import os
import platform
import shutil
import socket
import time
from pathlib import Path
from typing import Any

#: Fallback process start (used when ``/proc/self/stat`` is unavailable).
PROCESS_IMPORT_TIME = time.time()


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def os_name() -> str:
    """Pretty distro name from ``/etc/os-release`` or ``platform.platform()``."""
    for line in _read_text("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return platform.platform()


def cpu_model() -> str:
    for line in _read_text("/proc/cpuinfo").splitlines():
        if line.lower().startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.processor() or "unknown"


def cpu_count() -> int:
    return os.cpu_count() or 0


def load_average() -> tuple[float, float, float] | None:
    try:
        return os.getloadavg()
    except (OSError, AttributeError):
        return None


def meminfo() -> dict[str, int]:
    """``/proc/meminfo`` as ``{key: bytes}`` (all values are kB in the file)."""
    data: dict[str, int] = {}
    for line in _read_text("/proc/meminfo").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                data[parts[0][:-1]] = int(parts[1]) * 1024
            except ValueError:
                continue
    return data


def system_uptime() -> float:
    raw = _read_text("/proc/uptime").split()
    if raw:
        try:
            return float(raw[0])
        except ValueError:
            pass
    return PROCESS_IMPORT_TIME and (time.time() - PROCESS_IMPORT_TIME)


def process_uptime() -> float:
    """Seconds since this process started (``/proc/self/stat`` field 22)."""
    stat = _read_text("/proc/self/stat")
    if ") " in stat:
        rest = stat.rsplit(") ", 1)[1].split()
        try:
            start_ticks = int(rest[19])  # field 22 minus pid/comm/state offset
            ticks = os.sysconf("SC_CLK_TCK")
            return max(0.0, system_uptime() - start_ticks / ticks)
        except (IndexError, ValueError, OSError, AttributeError):
            pass
    return max(0.0, time.time() - PROCESS_IMPORT_TIME)


def process_rss() -> int:
    """Resident memory of this process in bytes (0 when unknown)."""
    for line in _read_text("/proc/self/status").splitlines():
        if line.startswith("VmRSS:"):
            try:
                return int(line.split()[1]) * 1024
            except (IndexError, ValueError):
                break
    return 0


def process_memory() -> dict[str, int]:
    """Process memory breakdown in bytes (``/proc/self/status`` on Linux).

    Mirrors what ``pm2`` shows (memory usage) with a bit more detail: current
    RSS, peak RSS, virtual size, anonymous/file pages.
    """
    wanted = {
        "VmRSS": "rss",
        "VmHWM": "peak",
        "VmSize": "vms",
        "RssAnon": "anon",
        "RssFile": "file",
        "RssShmem": "shmem",
        "VmData": "data",
        "VmStk": "stack",
        "Threads": "threads",
    }
    data: dict[str, int] = {}
    for line in _read_text("/proc/self/status").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].rstrip(":") in wanted:
            try:
                value = int(parts[1])
            except ValueError:
                continue
            key = wanted[parts[0].rstrip(":")]
            data[key] = value if key == "threads" else value * 1024
    return data


def process_cpu_seconds() -> float:
    """CPU time consumed by this process so far (user + system), seconds."""
    stat = _read_text("/proc/self/stat")
    if ") " in stat:
        rest = stat.rsplit(") ", 1)[1].split()
        try:
            utime = int(rest[11])  # field 14
            stime = int(rest[12])  # field 15
            return max(0.0, (utime + stime) / os.sysconf("SC_CLK_TCK"))
        except (IndexError, ValueError, OSError, AttributeError):
            pass
    try:
        times = os.times()
        return max(0.0, times.user + times.system)
    except (OSError, AttributeError):
        return 0.0


def process_cpu_percent(cpu_seconds: float, uptime: float) -> float:
    """Average CPU% since process start (pm2 reports a similar snapshot)."""
    if uptime <= 0:
        return 0.0
    return max(0.0, cpu_seconds / uptime * 100.0)


def sample_cpu_percent(interval: float = 0.2) -> float:
    """Instantaneous CPU% of this process, sampled over ``interval`` seconds.

    ``/proc/self/stat`` counters are cumulative, so a single read divided by
    the process age is meaningless for a freshly started process (a 0.2 s old
    interpreter shows 90%+). Two reads ``interval`` apart give the number pm2
    displays. Blocking for ~0.2 s; callers run this in a worker thread.
    """
    first = process_cpu_seconds()
    time.sleep(interval)
    second = process_cpu_seconds()
    return max(0.0, (second - first) / interval * 100.0)


def process_start_time() -> float | None:
    """Epoch seconds when this process started (``/proc/self/stat`` + btime)."""
    stat = _read_text("/proc/self/stat")
    if ") " not in stat:
        return None
    rest = stat.rsplit(") ", 1)[1].split()
    btime = None
    for line in _read_text("/proc/stat").splitlines():
        if line.startswith("btime "):
            try:
                btime = int(line.split()[1])
            except (IndexError, ValueError):
                btime = None
            break
    if btime is None:
        return None
    try:
        ticks = int(rest[19])  # field 22
        return btime + ticks / os.sysconf("SC_CLK_TCK")
    except (IndexError, ValueError, OSError, AttributeError):
        return None


def pm2_query(async_timeout: float = 2.0) -> list[dict[str, Any]]:
    """Best-effort ``pm2 jlist`` snapshot for the running bot (blocks ≤ ~2 s).

    Returns the PM2 process dict matching ``PM2_PROCESS_NAME`` (or every entry
    when no name is configured), or ``[]`` when pm2/pm2_home is unavailable.
    Called from a worker thread only.
    """
    binary = os.environ.get("PM2_BIN") or "pm2"
    if shutil.which(binary) is None:
        return []
    try:
        import subprocess

        completed = subprocess.run(
            [binary, "jlist"], capture_output=True, timeout=async_timeout, check=False
        )
        if completed.returncode != 0:
            return []
        entries = json.loads(completed.stdout or b"[]")
        return entries if isinstance(entries, list) else []
    except Exception:  # pragma: no cover - pm2 daemon missing / timeout
        return []


def pm2_uptime_seconds(raw: Any, now_ts: float | None = None) -> float | None:
    """Uptime from a ``pm2 jlist`` ``pm_uptime`` field.

    Older PM2 stores an epoch-ms start timestamp there; newer versions store
    seconds since start. Handle both.
    """
    if not isinstance(raw, (int, float)) or raw <= 0:
        return None
    now_ts = now_ts if now_ts is not None else datetime.datetime.now().timestamp()
    if raw > 10**11:
        return max(0.0, now_ts - raw / 1000.0)
    return float(raw)


def pm2_entry(entries: list[dict[str, Any]], name: str | None) -> dict[str, Any] | None:
    """Pick the ``pm2 jlist`` entry for ``name`` (first entry when no name)."""
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if name and entry.get("name") == name:
            return entry
    if not name and entries and isinstance(entries[0], dict):
        return entries[0]
    return None


def pm2_facts(entry: dict[str, Any] | None) -> dict[str, Any]:
    """Flatten the parts of a ``pm2 jlist`` entry the status report shows."""
    if not entry:
        return {}
    env = entry.get("pm2_env") or {}
    mono = entry.get("monit") or {}
    facts = {
        "pm2_id": entry.get("pm_id"),
        "pm2_name": entry.get("name"),
        "pm2_status": env.get("status"),
        "pm2_restarts": env.get("restart_time"),
        "pm2_uptime": env.get("pm_uptime"),
        "pm2_exec_mode": env.get("exec_mode"),
        "pm2_watching": env.get("watch"),
        "pm2_memory": mono.get("memory"),
        "pm2_cpu": mono.get("cpu"),
        "pm2_user": env.get("username"),
    }
    return {key: value for key, value in facts.items() if value is not None}


def process_user() -> str:
    """OS user running this process (``pm2 list`` shows the same column)."""
    try:
        import getpass

        return getpass.getuser()
    except Exception:  # pragma: no cover - no passwd entry in containers
        return str(os.environ.get("USER") or "unknown")


def process_threads() -> int:
    for line in _read_text("/proc/self/status").splitlines():
        if line.startswith("Threads:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                break
    return 0


def disk_usage(path: Path) -> dict[str, int]:
    try:
        usage = shutil.disk_usage(str(path))
        return {"total": usage.total, "used": usage.used, "free": usage.free}
    except OSError:
        return {}


def directory_size(path: Path) -> int:
    """Total bytes of files under ``path`` (0 when missing)."""
    try:
        if path.is_file():
            return path.stat().st_size
        total = 0
        for entry in path.iterdir():
            if entry.is_file():
                try:
                    total += entry.stat().st_size
                except OSError:
                    continue
        return total
    except OSError:
        return 0


def collect(
    base_dir: Path,
    db_path: Path | None = None,
    pm2_name: str | None = None,
    *,
    include_pm2: bool = True,
) -> dict[str, Any]:
    """Gather the Python process + host facts ``/status`` reports."""
    mem = meminfo()
    proc_mem = process_memory()
    proc_uptime = process_uptime()
    proc_cpu = process_cpu_seconds()
    instant_cpu = sample_cpu_percent()
    info: dict[str, Any] = {
        "hostname": socket.gethostname(),
        "os": os_name(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "cpu_model": cpu_model(),
        "cpu_count": cpu_count(),
        "load": load_average(),
        "mem_total": mem.get("MemTotal"),
        "mem_available": mem.get("MemAvailable", mem.get("MemFree")),
        "swap_total": mem.get("SwapTotal"),
        "swap_free": mem.get("SwapFree"),
        "system_uptime": system_uptime(),
        "process_uptime": proc_uptime,
        "process_rss": proc_mem.get("rss") or process_rss(),
        "process_threads": proc_mem.get("threads") or process_threads(),
        "process_memory": proc_mem,
        "process_cpu_seconds": proc_cpu,
        "process_cpu_percent": process_cpu_percent(proc_cpu, proc_uptime),
        "process_cpu_percent_now": instant_cpu,
        "process_started_at": process_start_time(),
        "process_user": process_user(),
        "python": platform.python_version(),
        "sqlite": _sqlite_version(),
        "disk": disk_usage(base_dir),
    }
    if db_path is not None:
        info["db_size"] = directory_size(Path(db_path))
    if include_pm2:
        info["pm2"] = pm2_facts(pm2_entry(pm2_query(), pm2_name))
    return info


def _sqlite_version() -> str:
    try:
        import sqlite3

        return sqlite3.sqlite_version
    except Exception:  # pragma: no cover - stdlib always present
        return "unknown"


def human_bytes(value: float | int | None) -> str:
    """Format a byte count as ``1.2 GB`` (``—`` when unknown)."""
    if value is None:
        return "—"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024 or unit == "TB":
            return f"{size:.1f} {unit}".replace(".0 ", " ")
        size /= 1024
    return f"{size:.1f} TB"


def human_duration(seconds: float | None) -> str:
    """``2 hari 3 jam 4 menit`` style duration; ``—`` when unknown."""
    if seconds is None:
        return "—"
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds} detik"
    parts: list[str] = []
    for label, size in (("hari", 86400), ("jam", 3600), ("menit", 60)):
        amount, seconds = divmod(seconds, size)
        if amount:
            parts.append(f"{amount} {label}")
    if seconds and not parts:
        parts.append(f"{seconds} detik")
    elif seconds and len(parts) < 2:
        parts.append(f"{seconds} detik")
    return " ".join(parts[:3])


# --------------------------------------------------------------------------- #
# Server location (public IP geolocation, cached)
# --------------------------------------------------------------------------- #

_GEO_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
GEO_TTL_SECONDS = 3600.0


def country_flag(country_code: str | None) -> str:
    """``"ID"`` -> ``"🇮🇩"`` (regional indicator symbols); empty when invalid."""
    code = (country_code or "").strip().upper()
    if len(code) != 2 or not code.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(char) - 65) for char in code)


def _geolocate(timeout: float) -> dict[str, Any] | None:
    import json
    import urllib.request

    def fetch(url: str) -> dict[str, Any] | None:
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return json.load(response)
        except Exception:
            return None

    payload = fetch("https://ipwho.is/")
    if isinstance(payload, dict) and payload.get("success"):
        connection = payload.get("connection") or {}
        return {
            "ip": payload.get("ip"),
            "country": payload.get("country"),
            "country_code": payload.get("country_code"),
            "city": payload.get("city"),
            "region": payload.get("region"),
            "isp": connection.get("isp") or connection.get("org"),
        }
    payload = fetch("http://ip-api.com/json/")
    if isinstance(payload, dict) and payload.get("status") == "success":
        return {
            "ip": payload.get("query"),
            "country": payload.get("country"),
            "country_code": payload.get("countryCode"),
            "city": payload.get("city"),
            "region": payload.get("regionName"),
            "isp": payload.get("isp"),
        }
    return None


def collect_location(timeout: float = 4.0) -> dict[str, Any] | None:
    """Public IP + country/city/ISP of this host; cached for an hour."""
    import time

    now = time.time()
    cached = _GEO_CACHE.get("data")
    if cached and now - float(_GEO_CACHE.get("at") or 0.0) < GEO_TTL_SECONDS:
        return cached
    data = _geolocate(timeout)
    if data:
        _GEO_CACHE["at"] = now
        _GEO_CACHE["data"] = data
    return data or cached
