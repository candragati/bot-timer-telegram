"""Admin-only commands: ``/log``, ``/eval``, ``/bash``, ``/restart_pull``.

Behaviour is preserved from the legacy ``bot_timer`` methods (same SUDO
check, same output format, same blocked ``/eval`` patterns). Process-level
helpers live in :mod:`timerbot.application.admin` so they can be unit-tested
without Telegram.
"""
from __future__ import annotations

import asyncio
import html
import contextlib
import datetime
import io
import json
import logging
import os
import platform
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from telegram import Message, Update
from telegram.error import BadRequest, NetworkError, RetryAfter, TimedOut
from telegram.ext import ContextTypes

from timerbot.application.admin import (
    DANGEROUS_EVAL_PATTERNS,
    TEXT_LIMIT,
    apply_log_pipeline,
    build_eval_namespace,
    capture_output,
    extract_and_reload_modules,
    parse_log_pipeline,
    resolve_log_file,
    run_shell_streaming,
)
from timerbot import __version__
from timerbot.domain.redaction import redact_ips
from timerbot.domain.safety import check_code_safety
from timerbot.infrastructure.telegram.rich import edit_rich
from timerbot.infrastructure.telegram.decorators import sudo_only
from timerbot.infrastructure.telegram.live import LiveRichMessage, code_block
from timerbot.infrastructure.telegram.runtime import get_runtime

logger = logging.getLogger(__name__)


async def _replace_wait(wait_msg: Message | None, update: Update, text: str,
                        **kwargs: Any) -> None:
    """Turn the ``wait...`` placeholder into the result (edit, not a new message).

    ``/log`` used to send a fresh reply and delete the placeholder, which left
    two bubbles in chat: "wait..." and then the result. Editing in place keeps
    one message; the placeholder is only deleted when the edit is impossible
    (e.g. a document has to be sent).
    """
    if wait_msg is not None:
        try:
            await wait_msg.edit_text(text, **kwargs)
            return
        except (BadRequest, TimedOut, NetworkError):
            pass
        except RetryAfter as exc:
            await asyncio.sleep(float(getattr(exc, "retry_after", 1) or 1) + 0.5)
            with contextlib.suppress(Exception):
                await wait_msg.edit_text(text, **kwargs)
                return
        with contextlib.suppress(Exception):
            await wait_msg.delete()
    await _reply(update, text, **kwargs)


def render_log_markdown(file_name: str, body: str, *, cut: int | None = None,
                        pipeline: list[str] | None = None) -> str:
    """Rich Markdown for a /log result: header line + fenced log body.

    The fence only wraps the log lines (never the whole message), so the
    header stays normal text and the log is monospaced without the gateway
    turning the message into one code block.
    """
    from timerbot.infrastructure.telegram.live import code_block

    body = body.rstrip("\n")
    lines = body.count("\n") + 1 if body else 0
    meta = [f"`{lines}` baris"]
    if cut is not None:
        meta.insert(0, f"`{cut}` baris terakhir")
    if pipeline:
        meta.append("filter " + "`" + " | ".join(pipeline) + "`")
    header = f"📄 `{file_name}` · " + " · ".join(meta)
    return f"{header}\n\n{code_block(body)}"


async def _replace_wait_rich(wait_msg: Message | None, update: Update, context: ContextTypes.DEFAULT_TYPE,
                             markdown: str, plain_text: str) -> None:
    """Edit the ``wait...`` placeholder into a rich message (plain fallback)."""
    from timerbot.infrastructure.telegram.rich import edit_rich, send_rich

    chat_id = getattr(getattr(wait_msg, "chat", None), "id", None)
    message_id = getattr(wait_msg, "message_id", None)
    if wait_msg is not None and chat_id is not None and message_id is not None:
        ok, _detail = await edit_rich(context, chat_id, message_id, markdown=markdown)
        if ok:
            return
        # The placeholder cannot take rich content: send the rich result and
        # drop the placeholder so the chat still shows ONE bubble.
        ok, _detail = await send_rich(context, chat_id, markdown=markdown)
        if ok:
            with contextlib.suppress(Exception):
                await wait_msg.delete()
            return
        await _replace_wait(wait_msg, update, plain_text, parse_mode=None)
        return
    ok, _detail = await send_rich(context, update.effective_chat.id, markdown=markdown)
    if not ok:
        await _reply(update, plain_text, parse_mode=None)


async def _reply(update: Update, text: str, **kwargs: Any) -> Message | None:
    message = update.effective_message
    if message is None:
        return None
    return await message.reply_text(text, **kwargs)


async def _edit(message: Message | None, text: str, **kwargs: Any) -> None:
    """Edit a status message; never let a Telegram hiccup abort the flow.

    ``/restart_pull`` edits the status message a dozen times. A single
    ``TimedOut``/``RetryAfter`` there used to bubble up into the catch-all
    handler, report a scary "Terjadi kesalahan" traceback, and skip the actual
    git pull — the operation had not failed, only the status edit did.
    """
    if message is None:
        return
    try:
        await message.edit_text(text, **kwargs)
    except BadRequest:
        # Markdown rejected the text (raw code/underscores): resend as plain
        # text instead of MarkdownV2-escaped text (backslashes are not escapes
        # in legacy Markdown and show up literally).
        with contextlib.suppress(Exception):
            plain_kwargs = {key: value for key, value in kwargs.items() if key != "parse_mode"}
            await message.edit_text(text, **plain_kwargs)
    except RetryAfter as exc:
        await asyncio.sleep(float(getattr(exc, "retry_after", 1) or 1) + 0.5)
        with contextlib.suppress(Exception):
            await message.edit_text(text, **kwargs)
    except (TimedOut, NetworkError) as exc:
        logger.warning("status edit skipped (%s): %s", type(exc).__name__, text[:60])


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


async def _safe_send(message: Message, text: str, **kwargs: Any) -> None:
    """``reply_text`` that survives Telegram timeouts/rate limits in error paths."""
    try:
        await message.reply_text(text, **kwargs)
    except RetryAfter as exc:
        await asyncio.sleep(float(getattr(exc, "retry_after", 1) or 1) + 0.5)
        with contextlib.suppress(Exception):
            await message.reply_text(text, **kwargs)
    except (TimedOut, NetworkError) as exc:
        logger.warning("error reply skipped (%s): %s", type(exc).__name__, text[:60])


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes()


# --------------------------------------------------------------------- /log
@sudo_only("⚠️ You don't have permission to access logs.")
async def get_log(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/log`` — download logs, last N lines (``-cut N``), or truncate (``-trun``)."""
    args = list(context.args or [])
    if not args:
        await _reply(
            update,
            "**Usage:**\n"
            "`/log`                       - Send main log\n"
            "`/log -cut N [file]`         - Send last N lines\n"
            "`/log -cut N | grep kata`    - Pipe the lines through shell filters\n"
            "`/log <file>`                - Send a specific log\n"
            "`/log -show`                 - List log files + size (rich)\n"
            "`/log -purge`                - Delete every file in logs/\n"
            "`/log -trun [file]`          - Truncate a log file",
            parse_mode="Markdown",
        )
        return
    settings = get_runtime(context).settings
    message = update.effective_message
    if message is None:
        return

    if "-show" in args:
        await _show_logs(update, context, settings)
        return

    if "-purge" in args:
        await _purge_logs(update, context, settings)
        return

    if "-trun" in args:
        try:
            file_path = resolve_log_file(args, settings.base_dir)

            def _truncate() -> None:
                file_path.parent.mkdir(parents=True, exist_ok=True)
                with file_path.open("w"):
                    pass

            await asyncio.to_thread(_truncate)
            await _reply(update, f"File '{file_path.name}' has been truncated successfully.")
        except Exception as exc:
            await _reply(update, f"Failed to truncate file: {exc}")
        return

    wait_msg = await message.reply_text("wait...")
    try:
        files = await asyncio.to_thread(lambda: sorted(settings.log_dir.iterdir()))
    except FileNotFoundError:
        await wait_msg.delete()
        await _reply(update, "Logs directory not found")
        return
    except Exception as exc:
        await wait_msg.delete()
        await _reply(update, f"Error accessing logs directory: {exc}")
        return

    text = message.text or ""
    # ``/log -cut 20 | grep foo`` : the head keeps the flags, everything after
    # the first ``|`` is a shell filter pipeline applied to the log content.
    head_text, pipeline = parse_log_pipeline(text)
    cut_match = re.search(r"\d+", head_text) if "-cut" in head_text else None
    cut = int(cut_match.group()) if cut_match else 100
    if pipeline:
        # The pipeline words are not flags/file names (``grep`` used to be read
        # as the log name -> "Log file not found"). Rebuild args from the head
        # before the first ``|`` only.
        args = head_text.split()[1:]
    # /log targets exactly ONE file: an explicit name (``/log srabat``) or the
    # main log. The old loop sent every file in logs/ (including rotated
    # backups), which flooded the chat with one message per file.
    named = _named_log_arg(args)
    candidates = [path for path in files if path.is_file()]
    if named:
        selected = [path for path in candidates if path.name == named or path.stem == named]
    else:
        main_log = settings.log_file
        selected = [path for path in candidates if path == main_log] or candidates[:1]
    try:
        if not selected:
            await _replace_wait(wait_msg, update, "Log file not found")
            return
        file_path = selected[0]
        if "-cut" in head_text or pipeline:
            lines = (await asyncio.to_thread(_read_text, file_path)).splitlines()
            last_lines = redact_ips("\n".join(lines[-cut:]))
            if pipeline:
                ok, filtered = await asyncio.to_thread(
                    apply_log_pipeline, last_lines, pipeline
                )
                if not ok:
                    await _replace_wait(wait_msg, update, f"Filter gagal: {filtered}")
                    return
                last_lines = filtered
                if not last_lines.strip():
                    await _replace_wait(
                        wait_msg, update,
                        f"Tidak ada baris cocok ({' | '.join(pipeline)}).",
                    )
                    return
            if len(last_lines) > TEXT_LIMIT:
                await message.reply_document(
                    document=io.BytesIO(last_lines.encode()),
                    filename=f"{file_path.name}_last_{cut}_lines.txt",
                    caption=f"Last {cut} lines of {file_path.name}",
                )
                with contextlib.suppress(Exception):
                    await wait_msg.delete()
            else:
                markdown = render_log_markdown(
                    file_path.name, last_lines, cut=cut, pipeline=pipeline or None
                )
                await _replace_wait_rich(wait_msg, update, context, markdown, last_lines)
        else:
            content = await asyncio.to_thread(_read_bytes, file_path)
            masked = redact_ips(content.decode("utf-8", errors="replace")).encode()
            await message.reply_document(
                document=io.BytesIO(masked), filename=file_path.name,
                caption=f"Full log file: {file_path.name}",
            )
            with contextlib.suppress(Exception):
                await wait_msg.delete()
    except Exception as exc:
        await _replace_wait(wait_msg, update, f"Failed to send log file: {exc}")


def _named_log_arg(args: list[str]) -> str:
    """Optional log name from ``/log <name>`` or ``/log -cut N <name>``."""
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg in {"-cut", "-trun", "-show", "-purge"}:
            skip_next = arg == "-cut"
            continue
        if arg.startswith("-") or arg.isdigit():
            continue
        return arg
    return ""


def log_entries(log_dir: Path) -> list[dict]:
    """Every file in ``log_dir`` with its size and mtime (sorted by name)."""
    import datetime

    entries: list[dict] = []
    try:
        paths = sorted(log_dir.iterdir())
    except OSError:
        return entries
    for path in paths:
        try:
            if not path.is_file():
                continue
            stat = path.stat()
        except OSError:
            continue
        entries.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "modified": datetime.datetime.fromtimestamp(stat.st_mtime).strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
            }
        )
    return entries


def render_log_list(entries: list[dict], log_dir: Path) -> str:
    """Rich Markdown table of the log files (name, size, modified)."""
    from timerbot.infrastructure.systeminfo import human_bytes

    total = sum(entry["size"] for entry in entries)
    lines = [
        "**📁 Log files**",
        "",
        f"`{log_dir}` · {len(entries)} file · total `{human_bytes(total)}`",
        "",
    ]
    if not entries:
        lines.append("_(kosong)_")
        return "\n".join(lines)
    lines += ["| File | Ukuran | Diubah |", "|:---|:---|:---|"]
    for entry in entries:
        lines.append(
            f"| `{entry['name']}` | `{human_bytes(entry['size'])}` | "
            f"`{entry['modified']}` |"
        )
    lines.append(f"| **Total** | **`{human_bytes(total)}`** | |")
    return "\n".join(lines)


async def _show_logs(update: Update, context: ContextTypes.DEFAULT_TYPE, settings: Any) -> None:
    """``/log -show`` — list the files in logs/ with readable sizes (rich)."""
    from timerbot.infrastructure.telegram.rich import send_rich

    message = update.effective_message
    if message is None:
        return
    entries = await asyncio.to_thread(log_entries, settings.log_dir)
    markdown = render_log_list(entries, settings.log_dir)
    ok, _detail = await send_rich(context, message.chat.id, markdown=markdown)
    if not ok:
        await message.reply_text(markdown)


async def _purge_logs(update: Update, context: ContextTypes.DEFAULT_TYPE, settings: Any) -> None:
    """``/log -purge`` — delete every file in logs/ (rich report).

    The rotating handler keeps an open file descriptor, so the active log file
    is truncated instead of unlinked: deleting it would make the bot keep
    logging into an unlinked inode and the file would never reappear on disk.
    Rotated backups are unlinked normally.
    """
    from timerbot.infrastructure.systeminfo import human_bytes
    from timerbot.infrastructure.telegram.rich import send_rich

    message = update.effective_message
    if message is None:
        return

    def _purge() -> dict:
        removed: list[tuple[str, int]] = []
        kept: list[tuple[str, int]] = []
        active = settings.log_file.resolve()
        try:
            paths = sorted(settings.log_dir.iterdir())
        except OSError as exc:
            return {"error": str(exc), "removed": [], "kept": []}
        for path in paths:
            if not path.is_file():
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            try:
                if path.resolve() == active:
                    # Truncate the live log file so the handler keeps writing.
                    with path.open("wb"):
                        pass
                    kept.append((path.name, size))
                else:
                    path.unlink()
                    removed.append((path.name, size))
            except OSError:
                kept.append((path.name, size))
        return {"removed": removed, "kept": kept, "error": None}

    result = await asyncio.to_thread(_purge)
    if result.get("error"):
        await _reply(update, f"Failed to purge logs: {result['error']}")
        return
    removed = result["removed"]
    kept = result["kept"]
    lines = ["**🧹 Logs purged**", ""]
    lines.append(f"Terhapus: `{len(removed)}` file · `{human_bytes(sum(s for _, s in removed))}`")
    lines.append(f"Dikosongkan: `{len(kept)}` file (log aktif tetap ditulis)")
    if removed:
        lines += ["", "| File dihapus | Ukuran |", "|:---|:---|"]
        for name, size in removed[:50]:
            lines.append(f"| `{name}` | `{human_bytes(size)}` |")
        if len(removed) > 50:
            lines.append(f"| _(+{len(removed) - 50} lagi)_ | |")
    markdown = "\n".join(lines)
    ok, _detail = await send_rich(context, message.chat.id, markdown=markdown)
    if not ok:
        await message.reply_text(markdown)



# --------------------------------------------------------------------- /bash
@sudo_only("⚠️ You don't have permission to use this command.", parse_mode="Markdown")
async def handle_bash(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/bash command`` — execute a shell command as a superuser.

    The status message is a Bot API 10.1 rich message edited in place while the
    command runs: output is streamed into the message tail (32 768-char limit
    instead of 4096) and edits are throttled by :class:`LiveRichMessage` so a
    chatty command cannot trigger Telegram flood limits. The final render is
    always forced.
    """
    try:
        args = list(context.args or [])
        if not args:
            await _reply(
                update,
                "**Usage:**\n`/bash command`\n\n**Example:**\n`/bash pip install yt-dlp`",
                parse_mode="Markdown",
            )
            return
        message = update.effective_message
        if message is None:
            return
        cmd = " ".join(args)
        live = LiveRichMessage(
            context, message.chat.id, reply_to=message.message_id, anchor=message
        )
        header = f"**$ {cmd}**\n\n"
        await live.start(header + "_menjalankan..._")

        async def on_output(accumulated: str) -> None:
            await live.update(header + _bash_preview(accumulated))

        if cmd.startswith("pip install"):
            pip_cmd = f"{sys.executable} -m {cmd}"
            success, output = await run_shell_streaming(pip_cmd, on_output)
            note = ""
            if success:
                _, reloaded = await asyncio.to_thread(extract_and_reload_modules, output)
                if reloaded:
                    note = f"\n\n♻️ Reloaded: {', '.join(reloaded)}"
            tail = output[-8000:]
            body = "✅ **Installed**" if success else "❌ **Installation failed!**"
            await live.finish(f"{header}{body}\n{code_block(tail) or '_(no output)_'}{note}")
            return

        success, output = await run_shell_streaming(cmd, on_output)
        output = strip_ansi(output)
        if success:
            if len(output) > live_limit():
                # Too big even for a rich message: keep the live view short and
                # attach the full output as a document instead of flooding chat.
                await live.finish(header + _bash_preview(output) + "\n\n📄 _lengkap di dokumen_")
                await message.reply_document(
                    document=io.BytesIO(output.encode()),
                    filename="output_bash.txt",
                    caption="**Bash Output**",
                    parse_mode="Markdown",
                )
            else:
                await live.finish(header + _bash_preview(output))
        else:
            await live.finish(
                f"{header}❌ **Exit non-zero**\n{_bash_preview(output)}"
            )
    except Exception as exc:
        await _reply(update, f"**Error executing command:**\n```\n{exc}```", parse_mode="Markdown")


def live_limit() -> int:
    """Characters a live rich view may use before falling back to a document."""
    from timerbot.infrastructure.telegram.live import DEFAULT_VISIBLE_CHARS

    return DEFAULT_VISIBLE_CHARS


_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def strip_ansi(text: str) -> str:
    """Remove ANSI colour/control sequences and collapse ``\r`` progress lines."""
    cleaned = _ANSI_RE.sub("", text)
    if "\r" in cleaned:
        cleaned = "\n".join(line.split("\r")[-1] for line in cleaned.split("\n"))
    return cleaned


def _bash_preview(output: str) -> str:
    """Code-fenced tail of ``output`` sized for a rich message."""
    from timerbot.infrastructure.telegram.live import code_block, tail_text

    output = strip_ansi(output)
    if not output.strip():
        return "_(no output)_"
    return code_block(tail_text(output))


# --------------------------------------------------------------------- /eval
@sudo_only("⚠️ You don't have permission to use this command.", parse_mode="Markdown")
async def handle_eval(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/eval python_code`` — evaluate Python in the bot process (superuser).

    The expression runs in a worker thread (``asyncio.to_thread``) so a
    blocking expression cannot freeze the event loop. Caveat: ``capture_output``
    redirects process-wide ``sys.stdout``/``sys.stderr``; concurrent log output
    may land in the captured buffer.
    """
    try:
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
            await _reply(update, "⚠️ Operation not permitted for security reasons.", parse_mode="Markdown")
            return
        msg = await message.reply_text("**Evaluating...**", parse_mode="Markdown")
        namespace = build_eval_namespace(update=update, context=context, message=message)
        stdout, stderr, result = await asyncio.to_thread(capture_output, code, namespace)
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
            await _reply(update, error_message)


# ------------------------------------------------------------- /restart_pull
async def _git(*args: str, cwd: Path) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        "git", *args, cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await process.communicate()
    return process.returncode or 0, stdout.decode(errors="replace")


async def resolve_pull_branch(settings, cwd: Path) -> str:
    """Pick the branch to pull: the checked-out branch wins.

    A working tree on ``refactor/...`` must never be compared against
    ``origin/master``: every legacy file (``v3/backup.py``, ``v3/modul/*.py``)
    then looks like an incoming change and trips the safety check.
    ``GIT_BRANCH`` is only consulted when HEAD is detached (or unreadable), and
    the remote default branch is the last resort.
    """
    code, out = await _git("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)
    current = out.strip()
    if code == 0 and current and current != "HEAD":
        return current
    configured = (getattr(settings, "git_branch", None) or "").strip()
    if configured:
        code, _ = await _git("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{configured}", cwd=cwd)
        if code == 0:
            return configured
    code, out = await _git("rev-parse", "--verify", "--quiet", "refs/remotes/origin/HEAD", cwd=cwd)
    if code == 0 and out.strip():
        return out.strip().rsplit("/", 1)[-1]
    return "master"


async def current_branch(cwd: Path) -> str:
    """Return the branch currently checked out (``HEAD`` when detached)."""
    code, out = await _git("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)
    name = out.strip()
    if code == 0 and name:
        return name
    return "unknown"


#: Seconds to wait for ``pm2 restart`` output (the call may kill this process
#: first when the bot itself is the PM2 app being restarted).
PM2_TIMEOUT = 10.0

#: Output fragments pm2 prints once it has accepted the restart. Its CLI often
#: exits non-zero when the caller IS the app being restarted (the "wait until
#: online" step cannot be satisfied by a process that was just killed, and the
#: env mismatch warning adds noise), so the accepted-action marker decides.
PM2_ACCEPTED_MARKERS = (
    "restartProcessId",
    "Applying action",
    "restarted",
    "✓",
)


def _pm2_accepted(returncode: int, output: str) -> bool:
    """True when pm2 accepted the restart, regardless of the CLI exit code."""
    if returncode == 0:
        return True
    return any(marker in output for marker in PM2_ACCEPTED_MARKERS)


async def pm2_restart(settings: Any) -> tuple[bool, str]:
    """Restart ``PM2_PROCESS_NAME`` through the PM2 CLI.

    Returns ``(ok, output)``. ``ok`` is ``False`` when ``PM2_PROCESS_NAME`` is
    unset or the CLI cannot be started. A success is reported when either the
    CLI exits 0, its output shows the restart was accepted (see
    :data:`PM2_ACCEPTED_MARKERS`), or the wait timed out because this process
    was killed mid-restart.
    """
    name = getattr(settings, "pm2_process_name", None)
    if not name:
        return False, "PM2_PROCESS_NAME belum diset"
    binary = getattr(settings, "pm2_bin", None) or "pm2"
    try:
        process = await asyncio.create_subprocess_exec(
            binary, "restart", name,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
    except FileNotFoundError:
        return False, f"`{binary}` tidak ditemukan"
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=PM2_TIMEOUT)
    except (TimeoutError, asyncio.TimeoutError):
        return True, "pm2 restart masih berjalan (proses ini ikut direstart)"
    output = stdout.decode(errors="replace").strip()
    return _pm2_accepted(process.returncode or 0, output), output


def _branch_html(active: str, target: str | None = None) -> str:
    text = f"Branch aktif: <code>{html.escape(active)}</code>"
    if target and target != active:
        text += f" → target: <code>{html.escape(target)}</code>"
    return text


def _syntax_error_html(changed: str, error_msg: str) -> str:
    """Render the safety-check error as HTML (<pre> block, no Markdown escapes)."""
    lines: list[str] = []
    for line in error_msg.strip("\n").splitlines():
        stripped = line.strip()
        if (
            len(stripped) > 2
            and stripped.startswith("*")
            and stripped.endswith("*")
            and stripped.count("*") == 2
        ):
            line = stripped.strip("*")
        lines.append(line)
    body = html.escape("\n".join(lines))
    return (
        f"❌ Error terdeteksi di <code>{html.escape(changed)}</code>:\n"
        f"<pre>{body}</pre>"
    )


def _split_safety_error(error_msg: str) -> tuple[str, str]:
    """Split the safety-check message into (summary, detail body)."""
    lines = error_msg.strip("\n").splitlines()
    summary = "Detail error"
    body_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if (
            not body_lines
            and len(stripped) > 2
            and stripped.startswith("*")
            and stripped.endswith("*")
            and stripped.count("*") == 2
        ):
            summary = stripped.strip("*")
            continue
        if stripped.startswith("*Error:*"):
            line = "Error:" + stripped[len("*Error:*"):]
        body_lines.append(line)
    return summary, "\n".join(body_lines).strip("\n")


def _syntax_error_rich_html(changed: str, error_msg: str, branch_html: str) -> str:
    """Rich message HTML: short header + collapsible <details> tray with <pre>."""
    summary, body = _split_safety_error(error_msg)
    return (
        f"❌ Error terdeteksi di <code>{html.escape(changed)}</code>\n\n"
        f"<details><summary>⚠️ {html.escape(summary)} (tap untuk detail)</summary>\n"
        f"<pre>{html.escape(body)}</pre>\n"
        f"</details>\n\n{branch_html}"
    )


def _git_error_rich_html(title: str, output: str, branch_html: str) -> str:
    """Rich message HTML for git failures: header + branch + collapsible output."""
    return (
        f"{title}\n\n{branch_html}\n\n"
        f"<details><summary>📄 Output git (tap untuk detail)</summary>\n"
        f"<pre>{html.escape((output or '').strip())}</pre>\n"
        f"</details>"
    )


def _branch_line(active: str, target: str | None = None) -> str:
    """``/restart_pull`` status footer: always show the active branch."""
    line = f"Branch aktif: `{active}`"
    if target and target != active:
        line += f" → target: `{target}`"
    return line


def _restart_payload(
    message: Message,
    *,
    msg: str,
    branch: str = "",
    commit: str = "",
    reason: str = "",
    message_id: int | None = None,
) -> dict:
    """Payload read back by ``app.notify_restart`` after the process comes up.

    ``message_id`` is the bot's own status message (the one the user sees), so
    the post-boot edit lands in place instead of creating a second message.
    """
    return {
        "cid": message.chat.id,
        "message_id": message_id if message_id is not None else message.message_id,
        "msg": msg,
        "branch": branch,
        "commit": commit,
        "reason": reason,
        "requested_at": time.time(),
        "pid": os.getpid(),
        "version": __version__,
        "python": platform.python_version(),
    }


async def _current_commit(cwd: Path) -> str:
    """Short SHA of ``HEAD`` (for the restart report); ``""`` when unknown."""
    code, out = await _git("rev-parse", "--short", "HEAD", cwd=cwd)
    return out.strip() if code == 0 else ""


@sudo_only("❌ Anda tidak memiliki akses untuk menggunakan perintah ini.")
async def restart(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/restart`` — restart the bot through PM2 (or re-exec when PM2 is unset)."""
    settings = get_runtime(context).settings
    message = update.effective_message
    if message is None:
        return
    active = await current_branch(settings.base_dir)
    commit = await _current_commit(settings.base_dir)
    status = await message.reply_text(
        f"🔄 Memulai ulang proses...\n{_branch_line(active)}", parse_mode="Markdown"
    )
    payload = _restart_payload(
        message,
        msg="🔄 Memulai ulang proses lewat /restart.",
        branch=active,
        commit=commit,
        reason="/restart",
        message_id=getattr(status, "message_id", None),
    )
    await asyncio.to_thread(
        settings.restart_file.write_text, json.dumps(payload), encoding="utf-8"
    )
    if settings.pm2_process_name:
        ok, output = await pm2_restart(settings)
        tail = f"\n```\n{output}\n```" if output else ""
        if ok:
            await _edit(
                status,
                f"✅ pm2 restart `{settings.pm2_process_name}` dikirim.\n"
                f"{_branch_line(active)}{tail}\n⏳ Menunggu bot online kembali...",
                parse_mode="Markdown",
            )
            return
        await asyncio.to_thread(settings.restart_file.unlink, missing_ok=True)
        await _edit(
            status,
            f"❌ Gagal restart via pm2:\n{_branch_line(active)}{tail}",
            parse_mode="Markdown",
        )
        return
    await _edit(
        status,
        f"⚠️ PM2_PROCESS_NAME belum diset; fallback re-exec proses sendiri.\n"
        f"{_branch_line(active)}",
        parse_mode="Markdown",
    )
    os.execl(sys.executable, sys.executable, *sys.argv)


@sudo_only("❌ Anda tidak memiliki akses untuk menggunakan perintah ini.")
async def restart_pull(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/restart_pull`` — git pull the configured branch, sanity-check .py files, re-exec."""
    settings = get_runtime(context).settings
    message = update.effective_message
    if message is None:
        return
    status = await message.reply_text("🔎 Memeriksa pembaruan dari GitHub...")
    try:
        active = await current_branch(settings.base_dir)
        await _edit(
            status,
            f"🔎 Memeriksa pembaruan dari GitHub...\n{_branch_line(active)}",
            parse_mode="Markdown",
        )
        code, output = await _git("fetch", cwd=settings.base_dir)
        if code != 0:
            await _edit(
                status,
                f"❌ Gagal fetch dari remote:\n{_branch_line(active)}\n```\n{output}```",
                parse_mode="Markdown",
            )
            return
        branch = await resolve_pull_branch(settings, settings.base_dir)
        await _edit(
            status,
            f"🔎 Memeriksa pembaruan dari GitHub...\n{_branch_line(active, branch)}",
            parse_mode="Markdown",
        )
        _, diff_output = await _git(
            "diff", "--name-only", f"HEAD...origin/{branch}", "--",
            ":(exclude,glob)**/config.py",
            cwd=settings.base_dir,
        )
        changed_files = [line for line in diff_output.strip().split("\n") if line]
        if not changed_files:
            await _edit(
                status,
                f"✅ Tidak ada pembaruan yang tersedia.\n{_branch_line(active, branch)}",
                parse_mode="Markdown",
            )
            return
        await _edit(
            status,
            f"🔍 Memeriksa file yang diperbarui...\n{_branch_line(active, branch)}",
            parse_mode="Markdown",
        )
        for changed in changed_files:
            if not changed.endswith(".py"):
                continue
            code, remote_content = await _git("show", f"origin/{branch}:{changed}", cwd=settings.base_dir)
            if code != 0:
                # Deleted on the remote branch: nothing left to check.
                logger.info("skipping %s (not in origin/%s)", changed, branch)
                continue
            is_safe, error_msg = await asyncio.to_thread(
                check_code_safety, remote_content, changed
            )
            if not is_safe:
                branch_html = _branch_html(active, branch)
                ok, _detail = await edit_rich(
                    context,
                    status.chat.id,
                    status.message_id,
                    html=_syntax_error_rich_html(changed, error_msg, branch_html),
                )
                if not ok:
                    await _edit(
                        status,
                        f"{_syntax_error_html(changed, error_msg)}\n{branch_html}",
                        parse_mode="HTML",
                    )
                return
        await _edit(
            status,
            f"✅ Pemeriksaan sintaks berhasil.\n🔄 Mengambil pembaruan...\n{_branch_line(active, branch)}",
            parse_mode="Markdown",
        )
        # Untracked files (logs, .env, __pycache__, ...) are NOT stashed by
        # ``git stash save`` without -u; they must not trigger the auto-stash
        # path, or ``stash pop`` then fails with "No stash entries found".
        _, status_out = await _git(
            "status", "--porcelain", "--untracked-files=no", cwd=settings.base_dir
        )
        stashed = bool(status_out.strip())
        if stashed:
            await _edit(
                status,
                f"📝 Ditemukan perubahan lokal, mencoba auto-stash...\n{_branch_line(active, branch)}",
                parse_mode="Markdown",
            )
            _, before_ref = await _git(
                "rev-parse", "--verify", "--quiet", "refs/stash", cwd=settings.base_dir
            )
            code, stash_out = await _git(
                "stash", "save", f"Auto stash before pull at {datetime.datetime.now()}",
                cwd=settings.base_dir,
            )
            if code != 0:
                await _edit(
                    status,
                    f"❌ Gagal melakukan auto-stash:\n{_branch_line(active, branch)}\n```\n{stash_out}```",
                    parse_mode="Markdown",
                )
                return
            _, after_ref = await _git(
                "rev-parse", "--verify", "--quiet", "refs/stash", cwd=settings.base_dir
            )
            # "No local changes to save" still exits 0 without creating a stash.
            stashed = bool(after_ref.strip()) and after_ref.strip() != before_ref.strip()
            if not stashed:
                logger.info("stash save produced no entry: %s", stash_out.strip())
        code, pull_output = await _git("pull", "origin", branch, cwd=settings.base_dir)
        if code != 0:
            branch_html = _branch_html(active, branch)
            ok, _detail = await edit_rich(
                context,
                status.chat.id,
                status.message_id,
                html=_git_error_rich_html("❌ Gagal melakukan git pull", pull_output, branch_html),
            )
            if not ok:
                await _edit(
                    status,
                    f"❌ Gagal melakukan git pull:\n{branch_html}\n"
                    f"<pre>{html.escape((pull_output or '').strip())}</pre>",
                    parse_mode="HTML",
                )
            return
        if stashed:
            code, stash_pop = await _git("stash", "pop", cwd=settings.base_dir)
            if code != 0:
                branch_html = _branch_html(active, branch)
                title = (
                    "⚠️ Berhasil pull tapi gagal mengembalikan perubahan lokal. "
                    "Silakan cek git stash list."
                )
                ok, _detail = await edit_rich(
                    context,
                    status.chat.id,
                    status.message_id,
                    html=_git_error_rich_html(title, stash_pop, branch_html),
                )
                if not ok:
                    await _edit(
                        status,
                        f"{title}\n{branch_html}\n"
                        f"<pre>{html.escape((stash_pop or '').strip())}</pre>",
                        parse_mode="HTML",
                    )
                return
        prev_msg = (
            f"✅ Pembaruan berhasil!\n{_branch_line(active, branch)}\n"
            f"📝 Git pull output:\n```\n{pull_output}\n```"
        )
        commit = await _current_commit(settings.base_dir)
        payload = json.dumps(
            _restart_payload(
                message,
                msg=prev_msg,
                branch=branch,
                commit=commit,
                reason=f"/restart_pull ({active} → {branch})",
                message_id=getattr(status, "message_id", None),
            )
        )
        await asyncio.to_thread(
            settings.restart_file.write_text, payload, encoding="utf-8"
        )
        if settings.pm2_process_name:
            await _edit(
                status,
                prev_msg + f"\n🔄 Meminta pm2 restart `{settings.pm2_process_name}`...",
                parse_mode="Markdown",
            )
            ok, pm2_output = await pm2_restart(settings)
            if not ok:
                await _edit(
                    status,
                    prev_msg
                    + f"\n❌ pm2 restart gagal:\n```\n{pm2_output}\n```\n"
                    + "Fallback re-exec proses...",
                    parse_mode="Markdown",
                )
                os.execl(sys.executable, sys.executable, *sys.argv)
            return
        await _edit(status, prev_msg + "\n🔄 Memulai ulang bot...", parse_mode="Markdown")
        os.execl(sys.executable, sys.executable, *sys.argv)
    except Exception as exc:  # pragma: no cover - process-level failure
        await asyncio.to_thread(settings.restart_file.unlink, missing_ok=True)
        error_traceback = traceback.format_exc()
        error_message = (
            f"❌ Terjadi kesalahan saat pembaruan/restart:\n"
            f"Error type: `{type(exc).__name__}`\nError message: `{exc}`\nTraceback:\n```\n{error_traceback}```"
        )
        try:
            if len(error_message) > TEXT_LIMIT:
                timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                short = (
                    f"❌ Terjadi kesalahan saat pembaruan/restart:\n"
                    f"Error type: `{type(exc).__name__}`\nError message: `{exc}`"
                )
                await _safe_send(message, short, parse_mode="Markdown")
                await message.reply_document(
                    document=io.BytesIO(error_message.encode()),
                    filename=f"error_{timestamp}.txt", caption="📁 Log detail error",
                )
            else:
                await _safe_send(message, error_message, parse_mode="Markdown")
        except Exception:
            logger.exception("restart_pull error reporting failed")
