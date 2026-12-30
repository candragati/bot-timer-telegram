"""Admin-only commands: ``/log``, ``/eval``, ``/bash``, ``/restart_pull``.

Behaviour is preserved from the legacy ``bot_timer`` methods (same SUDO
check, same output format, same blocked ``/eval`` patterns). The pure helpers
(``_meval``, ``extract_and_reload_modules``, ``resolve_log_file``) are
factored out so they can be unit-tested without Telegram.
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
import os
import re
import sys
import traceback
from pathlib import Path
from typing import Any

from telegram import Message, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..runtime import get_runtime
from ..utils.escaping import escape_markdown_v2
from ..utils.safety import check_code_safety

logger = logging.getLogger(__name__)

DANGEROUS_EVAL_PATTERNS = (
    "subprocess", "eval(", "exec(", "file.", ".unlink(", "shutil", "rmtree",
)
TEXT_LIMIT = 4096
PIP_INSTALL_RE = re.compile(r"Successfully installed ([a-zA-Z0-9_-]+)-[\d.]+")
PIP_SATISFIED_RE = re.compile(r"Requirement already satisfied: ([a-zA-Z0-9_-]+)")


def _is_sudo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    return user is not None and user.id in get_runtime(context).settings.sudo_ids


async def _reply(update: Update, text: str, **kwargs: Any) -> Message | None:
    message = update.effective_message
    if message is None:
        return None
    return await message.reply_text(text, **kwargs)


async def _edit(message: Message | None, text: str, **kwargs: Any) -> None:
    if message is None:
        return
    try:
        await message.edit_text(text, **kwargs)
    except BadRequest:
        with contextlib.suppress(Exception):
            await message.edit_text(escape_markdown_v2(text))


# --------------------------------------------------------------------- /log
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


async def get_log(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/log`` — download logs, last N lines (``-cut N``), or truncate (``-trun``)."""
    if not _is_sudo(update, context):
        await _reply(update, "?? You don't have permission to access logs.")
        return
    args = list(context.args or [])
    if not args:
        await _reply(
            update,
            "**Usage:**\n"
            "`/log`         - Send all logs\n"
            "`/log -cut N`  - Send last N lines\n"
            "`/log -trun`   - Truncate log file\n"
            "`/log -trun filename` - Truncate specific log",
            parse_mode="Markdown",
        )
        return
    settings = get_runtime(context).settings
    message = update.effective_message
    if message is None:
        return

    if "-trun" in args:
        try:
            file_path = resolve_log_file(args, settings.base_dir)
            file_path.parent.mkdir(parents=True, exist_ok=True)
            with file_path.open("w"):
                pass
            await _reply(update, f"File '{file_path.name}' has been truncated successfully.")
        except Exception as exc:
            await _reply(update, f"Failed to truncate file: {exc}")
        return

    wait_msg = await message.reply_text("wait...")
    try:
        files = sorted(settings.log_dir.iterdir())
    except FileNotFoundError:
        await wait_msg.delete()
        await _reply(update, "Logs directory not found")
        return
    except Exception as exc:
        await wait_msg.delete()
        await _reply(update, f"Error accessing logs directory: {exc}")
        return

    text = message.text or ""
    cut_match = re.search(r"\d+", text) if "-cut" in text else None
    cut = int(cut_match.group()) if cut_match else 100
    for file_path in files:
        if not file_path.is_file():
            continue
        try:
            if "-cut" in text:
                lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
                last_lines = "\n".join(lines[-cut:])
                if len(last_lines) > TEXT_LIMIT:
                    await message.reply_document(
                        document=io.BytesIO(last_lines.encode()),
                        filename=f"{file_path.name}_last_{cut}_lines.txt",
                        caption=f"Last {cut} lines of {file_path.name}",
                    )
                else:
                    await message.reply_text(last_lines, parse_mode=None)
            else:
                with file_path.open("rb") as handle:
                    await message.reply_document(
                        document=handle, filename=file_path.name,
                        caption=f"Full log file: {file_path.name}",
                    )
        except Exception as exc:
            await _reply(update, f"Failed to send log file '{file_path.name}': {exc}")
    with contextlib.suppress(Exception):
        await wait_msg.delete()


# --------------------------------------------------------------------- /bash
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


async def handle_bash(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/bash command`` — execute a shell command as a superuser."""
    try:
        if not _is_sudo(update, context):
            await _reply(update, "?? You don't have permission to use this command.", parse_mode="Markdown")
            return
        args = list(context.args or [])
        if not args:
            await _reply(
                update,
                "**Usage:**\n`/bash command`\n\n**Example:**\n`/bash pip install psutil`",
                parse_mode="Markdown",
            )
            return
        message = update.effective_message
        if message is None:
            return
        cmd = " ".join(args)
        if cmd.startswith("pip install"):
            msg = await message.reply_text("**Installing module...**", parse_mode="Markdown")
            success, output = await run_shell(f"{sys.executable} -m {cmd}")
            if success:
                _, reloaded = extract_and_reload_modules(output)
                if reloaded:
                    await _edit(msg, f"Reloaded modules: {', '.join(reloaded)}")
            else:
                await _edit(msg, f"**Installation failed!**\n\n```\n{output}```", parse_mode="Markdown")
            return
        msg = await message.reply_text("**Executing...**", parse_mode="Markdown")
        success, output = await run_shell(cmd)
        if success:
            if len(output) > TEXT_LIMIT:
                await message.reply_document(
                    document=io.BytesIO(output.encode()), filename="output_bash.txt",
                    caption="**Bash Output**", parse_mode="Markdown",
                )
                with contextlib.suppress(Exception):
                    await msg.delete()
            else:
                await _edit(msg, f"**Output:**\n```\n{output}```", parse_mode="Markdown")
        else:
            await _edit(msg, f"**Error:**\n```\n{output}```", parse_mode="Markdown")
    except Exception as exc:
        await _reply(update, f"**Error executing command:**\n```\n{exc}```", parse_mode="Markdown")


# --------------------------------------------------------------------- /eval
def _meval(code: str, globs: dict[str, Any]) -> Any:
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


def build_eval_namespace(update: Update, context: ContextTypes.DEFAULT_TYPE) -> dict[str, Any]:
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

    message = update.effective_message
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
        "rm": message.reply_to_message if message else None,
        "chat": update.effective_chat, "user": update.effective_user,
    }


def capture_output(code: str, namespace: dict[str, Any]) -> tuple[str, str, str]:
    """Run ``code`` in the eval namespace, capturing stdout/stderr/result."""
    stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
    result: Any = None
    with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
        try:
            result = _meval(code, namespace)
            if result is not None:
                namespace["_"] = result
                if isinstance(result, (Message, Update)):
                    result = json.dumps(result.to_dict(), indent=2, default=str)
                elif isinstance(result, (dict, list, tuple, set)):
                    result = json.dumps(result, indent=2, default=str)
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


async def handle_eval(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/eval python_code`` — evaluate Python in the bot process (superuser)."""
    try:
        if not _is_sudo(update, context):
            await _reply(update, "?? You don't have permission to use this command.", parse_mode="Markdown")
            return
        message = update.effective_message
        args = list(context.args or [])
        if not args or message is None:
            await _reply(
                update,
                "**Usage:**\n`/eval python_code`\n\n**Example:**\n`/eval 2 + 2`\n"
                "`/eval import platform; platform.python_version()`",
                parse_mode="Markdown",
            )
            return
        code = (message.text or "").split(None, 1)[1]
        if any(pattern in code.lower() for pattern in DANGEROUS_EVAL_PATTERNS):
            await _reply(update, "?? Operation not permitted for security reasons.", parse_mode="Markdown")
            return
        msg = await message.reply_text("**Evaluating...**", parse_mode="Markdown")
        namespace = build_eval_namespace(update, context)
        stdout, stderr, result = capture_output(code, namespace)
        parts = []
        if stdout:
            parts.append(f"**Stdout:**\n```\n{stdout}```")
        if stderr:
            parts.append(f"**Stderr:**\n```\n{stderr}```")
        if result:
            parts.append(f"**Result:**\n```\n{result}```")
        output_text = "\n\n".join(parts) if parts else "*(No output)*"
        if len(output_text) > TEXT_LIMIT:
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            payload = f"Code:\n{code}\n\n{output_text}".encode()
            await message.reply_document(
                document=io.BytesIO(payload), filename=f"output_eval_{timestamp}.txt",
                caption=f"Eval Output - {timestamp}", parse_mode="Markdown",
            )
            with contextlib.suppress(Exception):
                await msg.delete()
        else:
            await _edit(msg, f"**Code:**\n```python\n{code}```\n\n{output_text}", parse_mode="Markdown")
    except Exception:
        error_message = f"**Error executing code:**\n\n{traceback.format_exc()}"
        try:
            if len(error_message) > TEXT_LIMIT and update.effective_message is not None:
                timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                await update.effective_message.reply_document(
                    document=io.BytesIO(error_message.encode()),
                    filename=f"error_eval_{timestamp}.txt",
                    caption=f"Eval Error Log - {timestamp}",
                )
            else:
                await _reply(update, error_message, parse_mode="Markdown")
        except BadRequest:
            await _reply(update, escape_markdown_v2(error_message), parse_mode="Markdown")


# ------------------------------------------------------------- /restart_pull
async def _git(*args: str, cwd: Path) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        "git", *args, cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await process.communicate()
    return process.returncode or 0, stdout.decode(errors="replace")


async def restart_pull(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/restart_pull`` — git pull master, sanity-check .py files, re-exec."""
    if not _is_sudo(update, context):
        await _reply(update, "? Anda tidak memiliki akses untuk menggunakan perintah ini.")
        return
    settings = get_runtime(context).settings
    message = update.effective_message
    if message is None:
        return
    status = await message.reply_text("?? Memeriksa pembaruan dari GitHub...")
    branch = settings.git_branch
    try:
        code, output = await _git("fetch", cwd=settings.base_dir)
        if code != 0:
            await _edit(status, f"? Gagal fetch dari remote:\n```\n{output}```", parse_mode="Markdown")
            return
        _, diff_output = await _git(
            "diff", "--name-only", f"HEAD..origin/{branch}", "--", ":!config.py",
            cwd=settings.base_dir,
        )
        changed_files = [line for line in diff_output.strip().split("\n") if line]
        if not changed_files:
            await _edit(status, "? Tidak ada pembaruan yang tersedia.")
            return
        await _edit(status, "?? Memeriksa file yang diperbarui...")
        for changed in changed_files:
            if not changed.endswith(".py"):
                continue
            code, remote_content = await _git("show", f"origin/{branch}:{changed}", cwd=settings.base_dir)
            if code != 0:
                await _edit(
                    status,
                    f"? Error saat memeriksa file `{changed}`:\n```\n{remote_content}```",
                    parse_mode="Markdown",
                )
                return
            is_safe, error_msg = check_code_safety(remote_content, changed)
            if not is_safe:
                await _edit(status, f"? Error terdeteksi di `{changed}`:\n{error_msg}", parse_mode="Markdown")
                return
        await _edit(status, "? Pemeriksaan sintaks berhasil.\n?? Mengambil pembaruan...")
        _, status_out = await _git("status", "--porcelain", cwd=settings.base_dir)
        stashed = bool(status_out.strip())
        if stashed:
            await _edit(status, "?? Ditemukan perubahan lokal, mencoba auto-stash...")
            code, stash_out = await _git(
                "stash", "save", f"Auto stash before pull at {datetime.datetime.now()}",
                cwd=settings.base_dir,
            )
            if code != 0:
                await _edit(status, f"? Gagal melakukan auto-stash:\n```\n{stash_out}```", parse_mode="Markdown")
                return
        code, pull_output = await _git("pull", "origin", branch, cwd=settings.base_dir)
        if code != 0:
            await _edit(status, f"? Gagal melakukan git pull:\n```\n{pull_output}```", parse_mode="Markdown")
            return
        if stashed:
            code, _ = await _git("stash", "pop", cwd=settings.base_dir)
            if code != 0:
                await _edit(
                    status,
                    "?? Berhasil pull tapi gagal mengembalikan perubahan lokal. Silakan cek git stash list.",
                )
                return
        prev_msg = f"? Pembaruan berhasil!\nBranch: `{branch}`\n?? Git pull output:\n```\n{pull_output}\n```"
        settings.restart_file.write_text(
            json.dumps({"cid": message.chat.id, "message_id": message.message_id, "msg": prev_msg}),
            encoding="utf-8",
        )
        await _edit(status, prev_msg + "\n?? Memulai ulang bot...", parse_mode="Markdown")
        os.execl(sys.executable, sys.executable, *sys.argv)
    except Exception as exc:  # pragma: no cover - process-level failure
        settings.restart_file.unlink(missing_ok=True)
        error_traceback = traceback.format_exc()
        error_message = (
            f"? Terjadi kesalahan saat pembaruan/restart:\n"
            f"Error type: `{type(exc).__name__}`\nError message: `{exc}`\nTraceback:\n```\n{error_traceback}```"
        )
        try:
            if len(error_message) > TEXT_LIMIT:
                timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                short = (
                    f"? Terjadi kesalahan saat pembaruan/restart:\n"
                    f"Error type: `{type(exc).__name__}`\nError message: `{exc}`"
                )
                await message.reply_text(short, parse_mode="Markdown")
                await message.reply_document(
                    document=io.BytesIO(error_message.encode()),
                    filename=f"error_{timestamp}.txt", caption="?? Log detail error",
                )
            else:
                await message.reply_text(error_message, parse_mode="Markdown")
        except Exception:
            logger.exception("restart_pull error reporting failed")
