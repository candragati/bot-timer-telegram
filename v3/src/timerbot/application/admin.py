"""Admin command helpers (``/log``, ``/bash``, ``/eval``, ``/restart_pull``).

Process-level helpers factored out of the handlers so they can be unit-tested
without Telegram. ``capture_output`` runs untrusted admin code synchronously;
handlers execute it via ``asyncio.to_thread``.
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import datetime
import importlib
import io
import json
import logging
import re
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DANGEROUS_EVAL_PATTERNS = (
    "subprocess", "eval(", "exec(", "file.", ".unlink(", "shutil", "rmtree",
)
TEXT_LIMIT = 4096
PIP_INSTALL_RE = re.compile(r"Successfully installed ([a-zA-Z0-9_-]+)-[\d.]+")
PIP_SATISFIED_RE = re.compile(r"Requirement already satisfied: ([a-zA-Z0-9_-]+)")


def resolve_log_file(args: list[str], base_dir: Path) -> Path:
    """Resolve the ``/log -trun [name]`` target and ensure it stays in ``logs/``."""
    if len(args) < 2 or args[0] == "-trun":
        file_name = "srabat.log"
    else:
        file_name = f"{args[1]}.log"
    logs_dir = (base_dir / "logs").resolve()
    full_path = (base_dir / "logs" / file_name).resolve()
    if not str(full_path).startswith(str(logs_dir)):
        raise ValueError("Invalid file path")
    return full_path


def parse_log_pipeline(text: str) -> tuple[str, list[str]]:
    """Split ``/log -cut 20 | grep foo | head`` into (head, [stages]).

    The head is the part before the first ``|`` (flags like ``-cut``/file name);
    the rest is a list of shell filter stages the log content is piped through.
    """
    parts = text.split("|")
    return parts[0], [part.strip() for part in parts[1:] if part.strip()]


def apply_log_pipeline(content: str, stages: list[str], timeout: float = 15.0) -> tuple[bool, str]:
    """Pipe ``content`` through shell filter stages (``grep``/``head``/...).

    Executed by ``bash -c`` with the log text on stdin; sudo-only, like
    ``/bash``. ``grep`` uses exit status 1 for "no line matched", which is not
    an error here. Returns ``(ok, output)``.
    """
    if not stages:
        return True, content
    command = " | ".join(stages)
    try:
        completed = subprocess.run(  # noqa: S603 - sudo-only admin helper
            ["bash", "-c", command],
            input=content,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, f"pipeline time-out ({timeout:.0f} dtk)"
    except Exception as exc:  # pragma: no cover - missing bash etc.
        return False, f"pipeline gagal: {exc}"
    if completed.returncode not in (0, 1):
        return False, (completed.stderr or completed.stdout or f"exit {completed.returncode}").strip()
    return True, completed.stdout


async def run_shell(cmd: str, timeout: float = 120.0) -> tuple[bool, str]:
    """Run ``cmd`` in a shell without blocking the event loop."""
    process = await asyncio.create_subprocess_shell(
        cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        return False, "command timed out"
    success = process.returncode == 0
    output = stdout if success else stderr
    return success, output.decode(errors="replace").strip()


async def run_shell_streaming(
    cmd: str,
    on_output: Any,
    *,
    timeout: float = 600.0,
    chunk_size: int = 4096,
) -> tuple[bool, str]:
    """Run ``cmd`` and stream combined stdout/stderr to ``on_output(text)``.

    ``on_output`` is awaited with the accumulated output every time a chunk
    arrives (the caller throttles the Telegram edits). Returns
    ``(success, full_output)``; on timeout the process is killed and whatever
    was captured is still returned.
    """
    process = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    assert process.stdout is not None
    buffer = bytearray()
    timed_out = False

    async def _pump() -> None:
        while True:
            chunk = await process.stdout.read(chunk_size)
            if not chunk:
                break
            buffer.extend(chunk)
            await on_output(buffer.decode(errors="replace"))

    try:
        await asyncio.wait_for(_pump(), timeout)
    except (TimeoutError, asyncio.TimeoutError):
        # Python 3.11+ merges asyncio.TimeoutError into the builtin; 3.10 does not.
        timed_out = True
        _kill_process_group(process)
    await process.wait()
    output = buffer.decode(errors="replace").strip()
    if timed_out:
        output = (output + "\ncommand timed out").strip()
        return False, output
    return process.returncode == 0, output


def _kill_process_group(process: "asyncio.subprocess.Process") -> None:
    """Kill a shell and every child it spawned.

    ``process.kill()`` only signals the shell; grandchildren (``sleep 30`` in
    ``/bash sh -c '...; sleep 30'``) keep the stdout pipe open and the event
    loop waits for them at shutdown. The shell runs in its own session
    (``start_new_session=True``), so the whole group can be signalled.
    """
    import os
    import signal

    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except ProcessLookupError:
            pass


def extract_and_reload_modules(stdout: str) -> tuple[list[str], list[str]]:
    """Find pip-installed modules in output and reload those already imported."""
    module_names: list[str] = []
    for line in stdout.split("\n"):
        for pattern in (PIP_INSTALL_RE, PIP_SATISFIED_RE):
            match = pattern.search(line)
            if match:
                module_names.append(match.group(1).replace("-", "_"))
    importlib.invalidate_caches()
    reloaded: list[str] = []
    for module_name in module_names:
        if module_name in sys.modules:
            try:
                importlib.reload(sys.modules[module_name])
                reloaded.append(module_name)
            except Exception as exc:  # pragma: no cover - third-party reload issue
                logger.warning("Could not reload %s: %s", module_name, exc)
    return module_names, reloaded


def meval(code: str, globs: dict[str, Any]) -> Any:
    """Evaluate ``code`` and return the value of its last expression.

    Adapted from meval (https://github.com/penn5/meval) exactly as the legacy
    ``capture_output`` helper did, including the injected ``_ret`` list.
    """
    locs: dict[str, Any] = {}
    globs = globs.copy()
    root = ast.parse(code, "exec")
    statements = root.body
    ret_name = "_ret"
    while ret_name in globs or any(
        isinstance(node, ast.Name) and node.id == ret_name for node in ast.walk(root)
    ):
        ret_name = "_" + ret_name
    if not statements:
        return None
    if not any(isinstance(node, ast.Return) for node in statements):
        for index in range(len(statements)):
            if isinstance(statements[index], ast.Expr):
                if index == len(statements) - 1 or not isinstance(statements[index].value, ast.Call):
                    statements[index] = ast.copy_location(
                        ast.Expr(
                            ast.Call(
                                func=ast.Attribute(
                                    value=ast.Name(id=ret_name, ctx=ast.Load()),
                                    attr="append",
                                    ctx=ast.Load(),
                                ),
                                args=[statements[index].value],
                                keywords=[],
                            )
                        ),
                        statements[-1],
                    )
    ret_decl = ast.Assign(
        targets=[ast.Name(id=ret_name, ctx=ast.Store())],
        value=ast.List(elts=[], ctx=ast.Load()),
    )
    ast.fix_missing_locations(ret_decl)
    statements.insert(0, ret_decl)
    statements.append(ast.Return(value=ast.Name(id=ret_name, ctx=ast.Load())))
    function = ast.FunctionDef(
        name="tmp",
        args=ast.arguments(
            args=[], posonlyargs=[], kwonlyargs=[], kw_defaults=[], defaults=[],
            vararg=None, kwarg=None,
        ),
        body=statements,
        decorator_list=[],
        returns=None,
    )
    ast.fix_missing_locations(function)
    module = ast.parse("")
    module.body = [function]
    compiled = compile(module, "<string>", "exec")
    exec(compiled, globs, locs)  # noqa: S102 - intentional admin eval
    result = locs["tmp"]()
    if isinstance(result, list):
        result = [item for item in result if item is not None]
        return result[0] if len(result) == 1 else (result if result else None)
    return result


def capture_output(code: str, namespace: dict[str, Any]) -> tuple[str, str, str]:
    """Run ``code`` in the eval namespace, capturing stdout/stderr/result."""
    stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
    result: Any = None
    with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
        try:
            result = meval(code, namespace)
            if result is not None:
                namespace["_"] = result
                if isinstance(result, (dict, list, tuple, set)):
                    result = json.dumps(result, indent=2, default=str)
                elif hasattr(result, "to_dict") and callable(result.to_dict):
                    result = json.dumps(result.to_dict(), indent=2, default=str)
                elif hasattr(result, "__dict__") and not isinstance(result, type):
                    result = json.dumps(result.__dict__, indent=2, default=str)
        except Exception:
            traceback.print_exc(file=stderr_buf)
            result = None
    stdout, stderr = stdout_buf.getvalue(), stderr_buf.getvalue()
    stdout_buf.close()
    stderr_buf.close()
    result_str = str(result) if result is not None else ""
    if stdout and not result:
        result_str = ""
    return stdout, stderr, result_str


def build_eval_namespace(
    *, update: Any = None, context: Any = None, message: Any = None
) -> dict[str, Any]:
    """Prewired namespace available to ``/eval`` expressions."""
    import array
    import calendar
    import collections
    import csv
    import decimal
    import enum
    import fractions
    import itertools
    import math
    import platform
    import random
    import statistics
    import string
    import time
    import typing
    import uuid

    return {
        "math": math, "decimal": decimal, "fractions": fractions, "random": random,
        "statistics": statistics, "datetime": datetime, "time": time, "calendar": calendar,
        "json": json, "csv": csv, "re": re, "string": string, "collections": collections,
        "array": array, "itertools": itertools, "sys": sys, "platform": platform,
        "typing": typing, "enum": enum, "uuid": uuid, "_": None, "__name__": "__main__",
        "__package__": None, "True": True, "False": False, "None": None, "len": len,
        "range": range, "round": round, "sum": sum, "min": min, "max": max, "abs": abs,
        "all": all, "any": any, "enumerate": enumerate, "zip": zip, "map": map,
        "filter": filter, "sorted": sorted, "reversed": reversed,
        "randint": random.randint, "choice": random.choice, "shuffle": random.shuffle,
        "timestamp": lambda: datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pretty": lambda x: json.dumps(x, indent=2, ensure_ascii=False),
        "to_date": lambda x: datetime.datetime.strptime(x, "%Y-%m-%d"),
        "to_datetime": lambda x: datetime.datetime.strptime(x, "%Y-%m-%d %H:%M:%S"),
        "update": update, "context": context, "msg": message,
        "rm": getattr(message, "reply_to_message", None),
        "chat": getattr(update, "effective_chat", None),
        "user": getattr(update, "effective_user", None),
    }
