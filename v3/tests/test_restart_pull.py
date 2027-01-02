"""Tests for /restart_pull branch detection and missing-file handling."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from timerbot.config import Settings
from timerbot.infrastructure.telegram.handlers import admin
from tests.support import BotHarness, FakeUser


def _settings(tmp: str, git_branch: str = "") -> Settings:
    base = Path(tmp)
    return Settings(
        token="1:T", bot_api_url=None, base_dir=base, db_path=base / "d",
        log_dir=base / "l", gambar_dir=base / "g", static_dir=base / "s",
        git_branch=git_branch, restart_file=base / "restart.json",
    )


class ResolvePullBranchTests(unittest.IsolatedAsyncioTestCase):
    async def test_checked_out_branch_beats_configured_git_branch(self) -> None:
        """GIT_BRANCH=master must not make a refactor checkout diff against master."""

        async def fake_git(*args, cwd):
            if args[:2] == ("rev-parse", "--abbrev-ref"):
                return 0, "refactor/solid-async-ptb\n"
            return 0, "refs/remotes/origin/master\n"

        with patch.object(admin, "_git", side_effect=fake_git):
            branch = await admin.resolve_pull_branch(
                _settings("/tmp/t", git_branch="master"), Path("/tmp/t")
            )
        self.assertEqual(branch, "refactor/solid-async-ptb")

    async def test_configured_branch_used_when_head_is_detached(self) -> None:
        """Detached HEAD (CI checkout) falls back to GIT_BRANCH."""
        async def fake_git(*args, cwd):
            if args[:2] == ("rev-parse", "--abbrev-ref"):
                return 0, "HEAD\n"
            if args == ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/master"):
                return 0, ""
            return 0, "refs/remotes/origin/master\n"

        with patch.object(admin, "_git", side_effect=fake_git):
            branch = await admin.resolve_pull_branch(
                _settings("/tmp/t", git_branch="master"), Path("/tmp/t")
            )
        self.assertEqual(branch, "master")

    async def test_configured_branch_used_when_it_exists_on_remote(self) -> None:
        async def fake_git(*args, cwd):
            if args == ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/HEAD"):
                return 0, "refs/remotes/origin/master\n"
            if args == ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/master"):
                return 0, ""
            return 0, ""

        with patch.object(admin, "_git", side_effect=fake_git):
            branch = await admin.resolve_pull_branch(
                _settings("/tmp/t", git_branch="master"), Path("/tmp/t")
            )
        self.assertEqual(branch, "master")

    async def test_configured_branch_missing_falls_back_to_current(self) -> None:
        async def fake_git(*args, cwd):
            if args == ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/master"):
                return 128, ""
            if args == ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/HEAD"):
                return 0, "refs/remotes/origin/master\n"
            if args == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "refactor/solid-async-ptb\n"
            return 0, ""

        with patch.object(admin, "_git", side_effect=fake_git):
            branch = await admin.resolve_pull_branch(
                _settings("/tmp/t", git_branch="master"), Path("/tmp/t")
            )
        self.assertEqual(branch, "refactor/solid-async-ptb")

    async def test_empty_config_uses_current_branch(self) -> None:
        async def fake_git(*args, cwd):
            if args == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "refactor/solid-async-ptb\n"
            return 0, "refs/remotes/origin/master\n"

        with patch.object(admin, "_git", side_effect=fake_git):
            branch = await admin.resolve_pull_branch(_settings("/tmp/t"), Path("/tmp/t"))
        self.assertEqual(branch, "refactor/solid-async-ptb")


class RestartPullFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.git_calls: list[tuple] = []

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    def _fake_git(self, remote_show_code: int = 128):
        async def fake_git(*args, cwd):
            self.git_calls.append(args)
            if args[0] == "fetch":
                return 0, ""
            if args[:3] == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "refactor/solid-async-ptb\n"
            if args[:2] == ("rev-parse", "--verify"):
                return 0, "refs/remotes/origin/master\n"
            if args[0] == "diff":
                return 0, "cloudflare/github-webhook/deploy.py\n"
            if args[0] == "show":
                if remote_show_code != 0:
                    return remote_show_code, (
                        "fatal: path 'cloudflare/github-webhook/deploy.py' exists on disk,"
                        " but not in 'origin/master'"
                    )
                return 0, "print('ok')\n"
            if args[0] == "status":
                return 0, ""
            if args[0] == "pull":
                return 0, "Fast-forward\n"
            return 0, ""

        return fake_git

    async def test_missing_remote_file_is_skipped_not_fatal(self) -> None:
        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=self._fake_git(128)), patch.object(
            admin.os, "execl"
        ):
            await admin.restart_pull(update, context)
        status_msg = update.effective_message.replies_to[0]
        text = "\n".join(status_msg.edits)
        self.assertNotIn("Error saat memeriksa", text)
        self.assertIn("Pemeriksaan sintaks berhasil", text)

    async def test_existing_remote_py_file_is_safety_checked(self) -> None:
        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=self._fake_git(0)), patch.object(
            admin.os, "execl"
        ):
            await admin.restart_pull(update, context)
        status_msg = update.effective_message.replies_to[0]
        text = "\n".join(status_msg.edits)
        self.assertIn("Pemeriksaan sintaks berhasil", text)

    async def test_untracked_files_do_not_trigger_stash(self) -> None:
        """__pycache__/.env/logs show up in `git status --porcelain` but are not
        stashed by `git stash save`; the old code then failed on `stash pop`
        with 'No stash entries found'."""
        calls: list[tuple] = []

        async def fake_git(*args, cwd):
            calls.append(args)
            if args[:3] == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "refactor/solid-async-ptb\n"
            if args[:2] == ("rev-parse", "--verify"):
                return 0, ""
            if args[0] == "fetch":
                return 0, ""
            if args[0] == "diff":
                return 0, "v3/app.py\n"
            if args[0] == "show":
                return 0, "print('ok')\n"
            if args[0] == "status":
                return 0, ""
            if args[0] == "pull":
                return 0, "Fast-forward\n"
            return 0, ""

        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=fake_git), patch.object(
            admin.os, "execl"
        ):
            await admin.restart_pull(update, context)
        status = "\n".join(update.effective_message.replies_to[0].edits)
        self.assertNotIn("gagal mengembalikan", status)
        self.assertIn("Pembaruan berhasil", status)
        self.assertNotIn("stash", " ".join(args[0] for args in calls))

    async def test_no_stash_entry_means_nothing_to_restore(self) -> None:
        """`stash save` can exit 0 without creating refs/stash."""
        stash_refs = set()

        async def fake_git(*args, cwd):
            if args[:3] == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "refactor/solid-async-ptb\n"
            if args[:2] == ("rev-parse", "--verify") and "refs/stash" in args:
                return (0, "abc123\n") if stash_refs else (128, "")
            if args[0] == "fetch":
                return 0, ""
            if args[0] == "diff":
                return 0, "v3/app.py\n"
            if args[0] == "show":
                return 0, "print('ok')\n"
            if args[0] == "status":
                return 0, " M v3/app.py\n"
            if args[0] == "stash":
                return 0, "No local changes to save\n"
            if args[0] == "pull":
                return 0, "Fast-forward\n"
            return 0, ""

        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=fake_git), patch.object(
            admin.os, "execl"
        ):
            await admin.restart_pull(update, context)
        status = "\n".join(update.effective_message.replies_to[0].edits)
        self.assertNotIn("gagal mengembalikan", status)
        self.assertIn("Pembaruan berhasil", status)

    async def test_unsafe_remote_py_file_blocks_pull(self) -> None:
        async def fake_git(*args, cwd):
            if args[0] == "show":
                return 0, "print(undefined_name_for_test)\n"
            return await self._fake_git(0)(*args, cwd=cwd)

        rich_calls: list[dict] = []

        async def fake_edit_rich(context, chat_id, message_id, **kwargs):
            rich_calls.append(kwargs)
            return False, "stub"

        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=fake_git), patch.object(
            admin.os, "execl"
        ), patch.object(admin, "edit_rich", side_effect=fake_edit_rich):
            await admin.restart_pull(update, context)
        status_msg = update.effective_message.replies_to[0]
        text = "\n".join(status_msg.edits)
        self.assertIn("Error terdeteksi", text)
        self.assertEqual(len(rich_calls), 1)
        self.assertIn("<details>", rich_calls[0]["html"])
        self.assertIn("<pre>", rich_calls[0]["html"])

    async def test_unsafe_remote_py_file_uses_rich_error_report(self) -> None:
        async def fake_git(*args, cwd):
            if args[0] == "show":
                return 0, "print(undefined_name_for_test)\n"
            return await self._fake_git(0)(*args, cwd=cwd)

        rich_calls: list[dict] = []

        async def fake_edit_rich(context, chat_id, message_id, **kwargs):
            rich_calls.append(kwargs)
            return True, ""

        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=fake_git), patch.object(
            admin.os, "execl"
        ), patch.object(admin, "edit_rich", side_effect=fake_edit_rich):
            await admin.restart_pull(update, context)
        self.assertEqual(len(rich_calls), 1)
        html_text = rich_calls[0]["html"]
        self.assertIn("Error terdeteksi di <code>", html_text)
        self.assertIn("<details><summary>⚠️ NameError di baris 1", html_text)
        self.assertIn("<pre>", html_text)
        self.assertIn("Branch aktif: <code>", html_text)
        self.assertNotIn("\\_", html_text)


class BranchDisplayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_final_message_shows_active_branch(self) -> None:
        async def fake_git(*args, cwd):
            if args[:3] == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "refactor/solid-async-ptb\n"
            if args[0] == "fetch":
                return 0, ""
            if args[0] == "diff":
                return 0, "v3/app.py\n"
            if args[0] == "show":
                return 0, "print('ok')\n"
            if args[0] == "status":
                return 0, ""
            if args[0] == "pull":
                return 0, "Fast-forward\n"
            return 0, ""

        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=fake_git), patch.object(
            admin.os, "execl"
        ):
            await admin.restart_pull(update, context)
        status_msg = update.effective_message.replies_to[0]
        text = "\n".join(status_msg.edits)
        self.assertIn("Branch aktif: `refactor/solid-async-ptb`", text)

    async def test_no_update_message_shows_active_branch(self) -> None:
        async def fake_git(*args, cwd):
            if args[:3] == ("rev-parse", "--abbrev-ref", "HEAD"):
                return 0, "master\n"
            return 0, ""

        update, context = self.h.invoke("/restart_pull")
        with patch.object(admin, "_git", side_effect=fake_git), patch.object(
            admin.os, "execl"
        ):
            await admin.restart_pull(update, context)
        status_msg = update.effective_message.replies_to[0]
        text = "\n".join(status_msg.edits)
        self.assertIn("Branch aktif: `master`", text)

    async def test_git_error_rich_html_details_tray(self) -> None:
        text = admin._git_error_rich_html(
            "❌ Gagal melakukan git pull",
            "error: The following untracked working tree files\n v3/node_modules/x",
            admin._branch_html("refactor/solid-async-ptb"),
        )
        self.assertTrue(text.startswith("❌ Gagal melakukan git pull"))
        self.assertIn("<details><summary>📄 Output git (tap untuk detail)</summary>", text)
        self.assertIn("<pre>error: The following untracked", text)
        self.assertIn("Branch aktif: <code>refactor/solid-async-ptb</code>", text)

    async def test_syntax_error_html_no_markdown_escapes(self) -> None:
        text = admin._syntax_error_html(
            "v3/tests/test_sertifikat.py",
            "\n*SyntaxError di baris 242*\n\n240: x = 1\n242: def f(:\n*Error:* invalid syntax (x, line 242)",
        )
        self.assertIn("<code>v3/tests/test_sertifikat.py</code>", text)
        self.assertIn("<pre>", text)
        self.assertIn("SyntaxError di baris 242", text)
        self.assertIn("def f(:", text)
        self.assertNotIn("\\_", text)
        self.assertNotIn("\\`", text)
        self.assertEqual(
            admin._branch_html("refactor/solid-async-ptb", "master"),
            "Branch aktif: <code>refactor/solid-async-ptb</code> → target: <code>master</code>",
        )

    async def test_branch_line_shows_target_only_when_different(self) -> None:
        self.assertEqual(admin._branch_line("master"), "Branch aktif: `master`")
        self.assertEqual(
            admin._branch_line("refactor/solid-async-ptb", "master"),
            "Branch aktif: `refactor/solid-async-ptb` → target: `master`",
        )
        self.assertEqual(
            admin._branch_line("master", "master"), "Branch aktif: `master`"
        )

    async def test_current_branch_falls_back_to_unknown(self) -> None:
        async def fake_git(*args, cwd):
            return 128, ""

        with patch.object(admin, "_git", side_effect=fake_git):
            self.assertEqual(await admin.current_branch(Path("/tmp/t")), "unknown")


if __name__ == "__main__":
    unittest.main()
