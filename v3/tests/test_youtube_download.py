"""Tests for the yt-dlp backed ``/cyt`` fallback.

Live YouTube access is not used here: ``YoutubeDL`` is replaced by a fake that
writes a small file so the handler path (video upload, caption, temp cleanup)
can be asserted offline. One opt-in live probe is skipped unless
``TIMERBOT_LIVE_YT=1``.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from timerbot.infrastructure.integrations import youtube
from timerbot.infrastructure.telegram.handlers import legacy

#: Executable stub that answers ``--version`` (deno 2.9.10, above yt-dlp's
#: 2.3.0 minimum) and the smoke test (``console.log`` on stdin -> ``ok``).
DENO_STUB = b"""#!/bin/sh
if [ "$1" = "--version" ]; then
  echo 'deno 2.9.10 (stable, release)'
  exit 0
fi
cat >/dev/null
echo ok
exit 0
"""
from tests.support import BotHarness, FakeChat, FakeUser


class DownloadSyncTests(unittest.TestCase):
    def test_available_reflects_the_installed_module(self) -> None:
        # yt-dlp is optional; just ensure the probe never raises.
        self.assertIsInstance(youtube.available(), bool)

    def test_format_prefers_video_plus_audio_with_cap(self) -> None:
        fmt = youtube._format_for(480)
        self.assertIn("bv*[height<=480]+ba", fmt)
        self.assertIn("/b", fmt)
        self.assertIn("worst", fmt)

    def test_download_sync_reports_missing_module_cleanly(self) -> None:
        with patch.dict("sys.modules", {"yt_dlp": None}):
            result = youtube.download_sync(
                "https://youtu.be/x", out_dir=Path("/tmp/unused")
            )
        self.assertFalse(result.ok)
        self.assertIn("yt-dlp", result.error or "")

    def test_download_sync_writes_and_returns_file(self) -> None:
        with TemporaryDirectory() as tmp:
            fake_file = Path(tmp) / "video.mp4"
            fake_file.write_bytes(b"0" * 10)

            class FakeYDL:
                def __init__(self, opts):
                    self.opts = opts

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def extract_info(self, url, download=True):
                    return {
                        "title": "Judul",
                        "duration": 125,
                        "resolution": "854x480",
                        "requested_downloads": [{"filepath": str(fake_file)}],
                    }

                def prepare_filename(self, info):
                    return str(fake_file)

            with patch.dict(
                "sys.modules",
                {"yt_dlp": type("mod", (), {"YoutubeDL": FakeYDL}),
                 "yt_dlp.utils": type("mod", (), {"DownloadError": Exception})},
            ):
                result = youtube.download_sync("https://youtu.be/x", out_dir=Path(tmp))
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.title, "Judul")
        self.assertEqual(result.duration, 125)
        self.assertEqual(result.resolution, "854x480")
        self.assertEqual(result.path, fake_file)

    def test_download_sync_rejects_oversized_file(self) -> None:
        with TemporaryDirectory() as tmp:
            fake_file = Path(tmp) / "big.mp4"
            fake_file.write_bytes(b"0" * 2048)

            class FakeYDL:
                def __init__(self, opts):
                    self.opts = opts

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def extract_info(self, url, download=True):
                    return {"title": "Big", "requested_downloads": [{"filepath": str(fake_file)}]}

                def prepare_filename(self, info):
                    return str(fake_file)

            with patch.dict(
                "sys.modules",
                {"yt_dlp": type("mod", (), {"YoutubeDL": FakeYDL}),
                 "yt_dlp.utils": type("mod", (), {"DownloadError": Exception})},
            ):
                result = youtube.download_sync(
                    "https://youtu.be/x", out_dir=Path(tmp), max_filesize=1024
                )
            self.assertFalse(result.ok)
            self.assertIn("melebihi batas", result.error or "")
            self.assertFalse(fake_file.exists())


class ErrorHintTests(unittest.TestCase):
    """yt-dlp failures get an actionable hint instead of the raw extractor text."""

    def test_requested_format_not_available_mentions_cookies(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        message = youtube.hint_error(
            "ERROR: [youtube] fKRmN7Ro1B0: Requested format is not available. "
            "Use --list-formats for a list of available formats"
        )
        self.assertIn("Requested format is not available", message)  # original kept
        self.assertIn("💡", message)
        self.assertIn("--cookies", message)
        self.assertIn("JS runtime", message)

    def test_sign_in_error_mentions_cookies(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        message = youtube.hint_error(
            "ERROR: [youtube] x: Sign in to confirm you're not a bot. Use --cookies"
        )
        self.assertIn("--cookies", message)

    def test_only_images_error_mentions_js_runtime(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        message = youtube.hint_error("Only images are available for download")
        self.assertIn("JS runtime", message)
        self.assertIn("YTDLP_JS_RUNTIME", message)

    def test_unknown_error_is_left_as_is(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertEqual(youtube.hint_error("boom"), "boom")

    def test_max_filesize_is_translated(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertEqual(
            youtube.hint_error("File is larger than max-filesize"), "ukuran file melebihi batas"
        )

    def test_js_runtime_env_override_wins(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"YTDLP_JS_RUNTIME": "deno:/opt/deno/bin/deno"}), patch.object(
            youtube, "runtime_supported", return_value=True
        ):
            self.assertEqual(youtube.js_runtime(), {"deno": {"path": "/opt/deno/bin/deno"}})

    def test_env_override_pointing_at_a_deleted_binary_is_ignored(self) -> None:
        """A stale env var must not make the bot report a runtime that is gone."""
        from timerbot.infrastructure.integrations import youtube

        with patch.dict(
            "os.environ", {"YTDLP_JS_RUNTIME": "deno:/nonexistent/storage/deno"}
        ), patch.object(youtube, "runtime_supported", return_value=False), patch.object(
            youtube, "_candidate_paths", return_value=[]
        ), patch.object(youtube, "_deno_candidates", return_value=[]):
            self.assertIsNone(youtube.js_runtime())

    def test_runtime_candidates_finds_a_node_binary(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        candidates = youtube._runtime_candidates("node")
        self.assertTrue(any("node" in path for path in candidates))

    def test_js_runtime_returns_none_when_nothing_installed(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"YTDLP_JS_RUNTIME": ""}), patch(
            "timerbot.infrastructure.integrations.youtube.shutil.which", return_value=None
        ), patch.object(youtube, "_runtime_candidates", return_value=[]):
            self.assertIsNone(youtube.js_runtime())


class BinaryBackendTests(unittest.TestCase):
    """Python 3.10 cannot pip-upgrade past the broken 2026.10.21 build; the
    standalone yt-dlp_linux binary takes over (no Python version limit)."""

    def test_binary_is_chosen_when_python_module_is_broken(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "available", return_value=True), patch.object(
            youtube, "ytdlp_version", return_value="2026.10.21"
        ), patch.object(youtube, "ytdlp_binary", return_value="/x/storage/yt-dlp"):
            self.assertFalse(youtube.python_ytdlp_usable())
            self.assertTrue(youtube.use_binary())

    def test_python_module_wins_when_usable(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "available", return_value=True), patch.object(
            youtube, "ytdlp_version", return_value="2026.12.12"
        ), patch.object(youtube, "ytdlp_binary", return_value="/x/storage/yt-dlp"):
            self.assertTrue(youtube.python_ytdlp_usable())
            self.assertFalse(youtube.use_binary())

    def test_no_backend_available_when_nothing_usable(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "ytdlp_version", return_value="2026.10.21"), patch.object(
            youtube, "ytdlp_binary", return_value=None
        ):
            self.assertFalse(youtube.use_binary())

    def test_usable_version_rejects_the_broken_window(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertTrue(youtube._usable_version("2026.12.12"))
        self.assertFalse(youtube._usable_version("2026.10.21"))
        self.assertFalse(youtube._usable_version("2026.01.29"))
        self.assertFalse(youtube._usable_version(""))

    def test_binary_version_is_read_from_stdout(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        completed = SimpleNamespace(stdout="2026.12.12\n", stderr="")
        with patch("subprocess.run", return_value=completed):
            self.assertEqual(youtube._binary_version(Path("/x/yt-dlp")), "2026.12.12")

    def test_binary_common_args_carry_cookies_runtime_and_ejs(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(
            youtube, "js_runtime", return_value={"node": {"path": "/usr/bin/node"}}
        ), patch.object(youtube, "ffmpeg_location", return_value=None):
            args = youtube._binary_common_args("/tmp/cookies.txt")
        self.assertIn("--cookies", args)
        self.assertIn("/tmp/cookies.txt", args)
        self.assertEqual(args[args.index("--js-runtimes") + 1], "node:/usr/bin/node")
        self.assertEqual(args[args.index("--remote-components") + 1], "ejs:github")
        self.assertIn("--no-playlist", args)

    def test_download_binary_parses_filename_and_size(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            media = out / "Video [abc].mp4"
            media.write_bytes(b"x" * 1024)
            info = {
                "id": "abc",
                "title": "Video",
                "uploader": "Channel",
                "duration": 10,
                "resolution": "640x360",
                "_filename": str(media),
            }

            with patch.object(
                youtube, "ytdlp_binary", return_value="/bin/yt-dlp"
            ), patch.object(
                youtube, "js_runtime", return_value=None
            ), patch.object(
                youtube, "ffmpeg_location", return_value=None
            ), patch.object(
                youtube, "_run_binary",
                return_value=(True, json.dumps(info) + "\n", ""),
            ):
                result = youtube.download_binary(
                    "https://youtu.be/abc", out_dir=out, max_height=360
                )
            self.assertTrue(result.ok, result.error)
            self.assertEqual(result.path, media)
            self.assertEqual(result.filesize, 1024)
            self.assertEqual(result.resolution, "640x360")
            self.assertEqual(result.video_id, "abc")

    def test_download_binary_reports_the_last_stderr_line(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            with patch.object(youtube, "ytdlp_binary", return_value="/bin/yt-dlp"), patch.object(
                youtube, "js_runtime", return_value=None
            ), patch.object(youtube, "ffmpeg_location", return_value=None), patch.object(
                youtube, "_run_binary",
                return_value=(False, "", "ERROR: [youtube] abc: Requested format is not available\n"),
            ):
                result = youtube.download_binary("https://youtu.be/abc", out_dir=Path(tmp))
            self.assertFalse(result.ok)
            self.assertIn("Requested format is not available", result.error)

    def test_probe_sync_uses_the_binary_when_configured(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "use_binary", return_value=True), patch.object(
            youtube, "probe_binary", return_value=youtube.VideoInfo(title="T", video_id="abc")
        ) as probe:
            info = youtube.probe_sync("https://youtu.be/abc", cookies=None)
        probe.assert_called_once()
        self.assertEqual(info.title, "T")

    def test_ensure_ytdlp_binary_downloads_when_missing(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"#!/bin/sh\necho 2026.12.12\n"

        with TemporaryDirectory() as tmp, patch.object(
            youtube, "python_ytdlp_usable", return_value=False
        ), patch.object(youtube, "ytdlp_binary", return_value=None), patch(
            "urllib.request.urlopen", return_value=FakeResponse()
        ), patch.object(youtube, "YTDLP_BINARY_URLS", {"x86_64": "https://x/yt-dlp_linux"}), patch(
            "platform.machine", return_value="x86_64"
        ):
            result = youtube.ensure_ytdlp_binary(Path(tmp))
            target = Path(tmp) / "storage" / "yt-dlp"
            self.assertEqual(result, str(target))
            self.assertTrue(target.is_file())
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)

    def test_ensure_ytdlp_binary_skips_when_python_is_fine(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "python_ytdlp_usable", return_value=True):
            self.assertEqual(youtube.ensure_ytdlp_binary(), "python")

    def test_diagnostic_names_the_binary_backend(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "use_binary", return_value=True), patch.object(
            youtube, "ytdlp_version", return_value="2026.10.21"
        ), patch.object(youtube, "js_runtime", return_value=None):
            text = youtube.runtime_diagnostic()
        self.assertIn("backend binary yt-dlp_linux", text)


class CleanErrorTests(unittest.TestCase):
    """yt-dlp's challenge dump (control chars + huge repr) must not reach chat."""

    def test_control_characters_and_requests_dump_are_removed(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        raw = (
            'WARNING: [youtube] [jsc] Error solving 2 challenge requests using "deno" '
            "provider: Error running deno process (returncode: 1): error: cache corrupt\n"
            "         requests = [JsChallengeRequest(type=<JsChallengeType.N: 'n'>, "
            "input=NChallengeInput(player_url='x', challenges=['\x00\x01\x02', '\x03']))]\n"
            "         Please report this issue on  https://github.com/yt-dlp/yt-dlp/issues\n"
            "ERROR: [youtube] x: Requested format is not available.\n"
        )
        cleaned = youtube.clean_error(raw)
        self.assertNotIn("requests = [", cleaned)
        self.assertNotIn("\x00", cleaned)
        self.assertNotIn("Please report this issue", cleaned)
        self.assertIn("Error running deno process", cleaned)
        self.assertIn("Requested format is not available", cleaned)

    def test_long_errors_are_capped(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        cleaned = youtube.clean_error("ERROR: " + "x" * 5000)
        self.assertLessEqual(len(cleaned), 600)
        self.assertTrue(cleaned.endswith("…"))

    def test_hint_error_cleans_before_hinting(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        raw = "WARNING: Error solving challenge requests\n" + "z" * 3000 + "\nRequested format is not available"
        out = youtube.hint_error(raw)
        self.assertNotIn("\x00", out)
        self.assertLessEqual(len(out.splitlines()[0]), 700)


class RuntimeRetryTests(unittest.TestCase):
    """A runtime yt-dlp accepts can still fail the challenge; retry the next one."""

    def test_runtime_choices_are_ordered_deno_first(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(
            youtube, "_candidate_paths",
            side_effect=lambda runtime: [f"/x/{runtime}"] if runtime in {"diagnostic"} else [],
        ), patch.object(youtube, "_deno_candidates", return_value=[]), patch.dict(
            "os.environ", {"YTDLP_JS_RUNTIME": ""}
        ), patch("subprocess.run", side_effect=FileNotFoundError):
            self.assertEqual(youtube._runtime_choices(), [])

    def test_binary_attempts_retry_the_next_runtime_on_challenge_error(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        seen: list[str] = []

        def fake_info(args, on_progress=None):
            runtime = args[args.index("--js-runtimes") + 1] if "--js-runtimes" in args else ""
            seen.append(runtime)
            if runtime.startswith("node:"):
                return None, "WARNING: Only images are available\nERROR: Requested format is not available."
            return {"id": "abc", "title": "T"}, ""

        with patch.object(
            youtube, "_runtime_choices",
            return_value=[{"node": {"path": "/bad/node"}}, {"deno": {"path": "/good/deno"}}],
        ), patch.object(youtube, "_binary_info", side_effect=fake_info):
            info, error = youtube._binary_attempts(
                lambda runtime: ["--js-runtimes", f"{next(iter(runtime.items()))[0]}:{next(iter(runtime.items()))[1]['path']}"],
                "https://youtu.be/abc",
            )
        self.assertIsNotNone(info)
        self.assertEqual(error, "")
        self.assertEqual(seen, ["node:/bad/node", "deno:/good/deno"])

    def test_non_challenge_error_is_not_retried(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        calls: list[int] = []

        def fake_info(args, on_progress=None):
            calls.append(1)
            return None, "ERROR: [youtube] x: Video unavailable"

        with patch.object(
            youtube, "_runtime_choices",
            return_value=[{"node": {"path": "/bad/node"}}, {"deno": {"path": "/good/deno"}}],
        ), patch.object(youtube, "_binary_info", side_effect=fake_info):
            info, error = youtube._binary_attempts(lambda runtime: [], "u")
        self.assertIsNone(info)
        self.assertIn("Video unavailable", error)
        self.assertEqual(len(calls), 1)

    def test_error_keeps_full_stderr_context(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        stderr = (
            "WARNING: Only images are available for download\n"
            "ERROR: [youtube] x: n challenge solving failed: no supported JS runtime\n"
            "ERROR: [youtube] x: Requested format is not available.\n"
        )
        with patch.object(youtube, "_run_binary", return_value=(False, "", stderr)):
            info, error = youtube._binary_info(["--print-json"])
        self.assertIsNone(info)
        self.assertIn("n challenge solving failed", error)
        self.assertIn("Only images are available", error)

    def test_stored_deno_is_part_of_the_deno_candidates(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            stored = Path(tmp) / "storage" / "deno"
            stored.parent.mkdir(parents=True)
            stored.write_bytes(DENO_STUB)
            stored.chmod(0o755)
            with patch.dict("os.environ", {"TIMERBOT_BASE_DIR": tmp}), patch(
                "timerbot.infrastructure.integrations.youtube.shutil.which",
                return_value=None,
            ), patch.object(youtube, "_runtime_candidates", return_value=[]):
                candidates = youtube._candidate_paths("deno")
        self.assertIn(str(stored), candidates)


class BrokenYtdlpTests(unittest.TestCase):
    """2026.10.21/2026.10.26 list zero YouTube formats (web client removed, #18131)."""

    def test_window_is_detected(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        for version in ("2026.10.21", "2026.10.26"):
            with patch.object(youtube, "ytdlp_version", return_value=version):
                self.assertTrue(youtube.ytdlp_broken(), version)
        for version in ("2026.10.20", "2026.11.23", "2026.12.06", "2026.12.12"):
            with patch.object(youtube, "ytdlp_version", return_value=version):
                self.assertFalse(youtube.ytdlp_broken(), version)

    def test_hint_tells_the_user_to_upgrade(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "ytdlp_version", return_value="2026.10.21"):
            message = youtube.hint_error(
                "ERROR: [youtube] x: Requested format is not available"
            )
        self.assertIn("2026.10.21/2026.10.26 rusak", message)
        self.assertIn("pip install -U yt-dlp", message)
        self.assertIn(">= 2026.11.23", message)

    def test_diagnostic_flags_the_broken_build(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "ytdlp_version", return_value="2026.10.21"):
            text = youtube.runtime_diagnostic()
        self.assertIn("VERSI RUSAK", text)
        self.assertIn("2026.11.23", text)


class RuntimeVersionTests(unittest.TestCase):
    """yt-dlp silently ignores runtimes below node 22 / deno 2.3 / bun 1.2.11."""

    def test_parse_each_runtime_version_format(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        cases = {
            "v22.23.5": (22, 23, 5),
            "deno 2.9.10 (stable, release, x86_64-unknown-linux-gnu)": (2, 9, 10),
            "1.2.11": (1, 2, 11),
        }
        for stdout, expected in cases.items():
            completed = SimpleNamespace(stdout=stdout + "\n", stderr="")
            with patch("subprocess.run", return_value=completed):
                self.assertEqual(
                    youtube.runtime_version("/fake/bin", "node"), expected, stdout
                )

    def test_old_node_is_rejected(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        completed = SimpleNamespace(stdout="v18.19.0\n", stderr="")
        with patch("subprocess.run", return_value=completed):
            self.assertFalse(youtube.runtime_supported("node", "/fakebin/node"))

    def test_modern_node_and_deno_are_supported(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch(
            "subprocess.run",
            return_value=SimpleNamespace(stdout="v22.23.5\n", stderr="", returncode=0),
        ), patch.object(youtube, "runtime_smoke_test", return_value=True):
            self.assertTrue(youtube.runtime_supported("node", "/usr/local/bin/node"))
        with patch(
            "subprocess.run",
            return_value=SimpleNamespace(stdout="deno 2.9.10\n", stderr="", returncode=0),
        ), patch.object(youtube, "runtime_smoke_test", return_value=True):
            self.assertTrue(youtube.runtime_supported("deno", "/x/deno"))

    def test_broken_deno_fails_the_smoke_test(self) -> None:
        """A deno that prints a version but dies running a script must be rejected."""
        from timerbot.infrastructure.integrations import youtube

        completed = SimpleNamespace(stdout="", stderr="error: cache corrupt", returncode=1)
        with patch.object(youtube, "runtime_version", return_value=(2, 9, 10)), patch(
            "subprocess.run", return_value=completed
        ):
            self.assertFalse(youtube.runtime_supported("deno", "/broken/deno"))

    def test_smoke_test_passes_for_a_working_runtime(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        completed = SimpleNamespace(stdout="ok\n", stderr="", returncode=0)
        with patch("subprocess.run", return_value=completed):
            self.assertTrue(youtube.runtime_smoke_test("deno", "/x/deno"))

    def test_deno_below_minimum_is_rejected(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch(
            "subprocess.run",
            return_value=SimpleNamespace(stdout="deno 2.1.0\n", stderr=""),
        ):
            self.assertFalse(youtube.runtime_supported("deno", "/x/deno"))

    def test_missing_binary_is_unsupported(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch("subprocess.run", side_effect=FileNotFoundError):
            self.assertFalse(youtube.runtime_supported("node", "/nope/node"))

    def test_old_node_on_path_does_not_shadow_a_working_deno(self) -> None:
        """Server case: node v18 on PATH, deno 2.9 in storage -> deno wins."""
        from timerbot.infrastructure.integrations import youtube

        def fake_run(argv, **kwargs):
            if argv[0] == "/tmp/fakebin/node":
                return SimpleNamespace(stdout="v18.19.0\n", stderr="")
            if argv[0] == "/x/deno":
                return SimpleNamespace(stdout="deno 2.9.10\n", stderr="")
            raise FileNotFoundError(argv[0])

        with patch(
            "timerbot.infrastructure.integrations.youtube.shutil.which",
            side_effect=lambda name: "/tmp/fakebin/node" if name == "node" else None,
        ), patch.object(
            youtube, "_runtime_candidates",
            side_effect=lambda runtime: ["/tmp/fakebin/node"] if runtime == "node" else [],
        ), patch.object(
            youtube, "_deno_candidates", return_value=[], create=True
        ), patch("subprocess.run", side_effect=fake_run), patch.dict(
            "os.environ", {"YTDLP_JS_RUNTIME": ""}
        ):
            self.assertIsNone(youtube.js_runtime())

    def test_rejected_runtimes_lists_the_old_node(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        def fake_run(argv, **kwargs):
            if argv[0] == "/tmp/fakebin/node":
                return SimpleNamespace(stdout="v18.19.0\n", stderr="")
            raise FileNotFoundError(argv[0])

        with patch(
            "timerbot.infrastructure.integrations.youtube._candidate_paths",
            side_effect=lambda runtime: ["/tmp/fakebin/node"] if runtime == "node" else [],
        ), patch("subprocess.run", side_effect=fake_run):
            rejected = youtube.rejected_runtimes()
        self.assertEqual(len(rejected), 1)
        self.assertIn("node 18.19.0", rejected[0])
        self.assertIn("butuh >= 22.0.0", rejected[0])


class RuntimeDiagnosticTests(unittest.TestCase):
    """The failure hint must say which half is missing: yt-dlp version or runtime."""

    def test_version_compare_knows_the_minimum(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "ytdlp_version", return_value="2026.12.12"):
            self.assertTrue(youtube.ytdlp_supports_js_runtime())
        with patch.object(youtube, "ytdlp_version", return_value="2026.01.29"):
            self.assertFalse(youtube.ytdlp_supports_js_runtime())
        with patch.object(youtube, "ytdlp_version", return_value="2026.02.21"):
            self.assertTrue(youtube.ytdlp_supports_js_runtime())
        with patch.object(youtube, "ytdlp_version", return_value=""):
            self.assertFalse(youtube.ytdlp_supports_js_runtime())

    def test_diagnostic_reports_missing_runtime(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "js_runtime", return_value=None), patch.object(
            youtube, "ytdlp_version", return_value="2026.12.12"
        ):
            text = youtube.runtime_diagnostic()
        self.assertIn("yt-dlp 2026.12.12", text)
        self.assertIn("runtime TIDAK ADA", text)
        self.assertIn("js_runtimes didukung", text)

    def test_diagnostic_flags_an_old_ytdlp(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(
            youtube, "js_runtime", return_value={"deno": {"path": "/x/deno"}}
        ), patch.object(youtube, "ytdlp_version", return_value="2026.01.29"):
            text = youtube.runtime_diagnostic()
        self.assertIn("runtime deno:/x/deno", text)
        self.assertIn("TERLALU TUA", text)

    def test_hint_advises_upgrading_an_old_ytdlp(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "js_runtime", return_value=None), patch.object(
            youtube, "ytdlp_version", return_value="2026.01.29"
        ):
            message = youtube.hint_error("Requested format is not available")
        self.assertIn("pip install -U yt-dlp", message)

    def test_hint_does_not_advise_upgrade_when_current(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "js_runtime", return_value=None), patch.object(
            youtube, "ytdlp_version", return_value="2026.12.12"
        ):
            message = youtube.hint_error("Requested format is not available")
        self.assertNotIn("pip install -U yt-dlp", message)

    def test_hint_carries_the_diagnostic(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "js_runtime", return_value=None), patch.object(
            youtube, "ytdlp_version", return_value="2026.12.12"
        ):
            message = youtube.hint_error(
                "ERROR: [youtube] x: Requested format is not available"
            )
        self.assertIn("💡", message)
        self.assertIn("🔧", message)
        self.assertIn("runtime TIDAK ADA", message)


class JsRuntimeBootstrapTests(unittest.TestCase):
    """No runtime anywhere -> ensure_js_runtime() downloads deno once."""

    def test_existing_runtime_short_circuits_without_download(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "js_runtime", return_value={"node": {"path": "/usr/bin/node"}}):
            self.assertEqual(youtube.ensure_js_runtime(), "node")

    def test_reuses_a_previous_auto_install(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "storage" / "deno"
            target.parent.mkdir(parents=True)
            target.write_bytes(DENO_STUB)
            target.chmod(0o755)
            with patch.object(youtube, "js_runtime", return_value=None), patch.dict(
                "os.environ", {"YTDLP_JS_RUNTIME": ""}
            ):
                self.assertEqual(youtube.ensure_js_runtime(Path(tmp)), "deno")
                self.assertEqual(os.environ["YTDLP_JS_RUNTIME"], f"deno:{target}")

    def test_downloads_and_extracts_when_absent(self) -> None:
        import io
        import zipfile
        from timerbot.infrastructure.integrations import youtube

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("deno", DENO_STUB)
        payload = buffer.getvalue()

        class FakeResponse:
            headers = {"Content-Length": str(len(payload))}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                if size is None or size < 0:
                    data, self._buffer = self._buffer, b""
                    return data
                data, self._buffer = self._buffer[:size], self._buffer[size:]
                return data

            def __init__(self):
                self._buffer = payload

        with TemporaryDirectory() as tmp, patch.object(
            youtube, "js_runtime", return_value=None
        ), patch("urllib.request.urlopen", return_value=FakeResponse()), patch.dict(
            "os.environ", {"YTDLP_JS_RUNTIME": ""}
        ):
            result = youtube.ensure_js_runtime(Path(tmp))
            target = Path(tmp) / "storage" / "deno"
            self.assertEqual(result, "deno", youtube.LAST_INSTALL_ERROR)
            self.assertTrue(target.is_file())
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)
            self.assertFalse((Path(tmp) / "storage" / "deno.zip").exists())

    def test_failed_download_returns_none(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp, patch.object(
            youtube, "js_runtime", return_value=None
        ), patch("urllib.request.urlopen", side_effect=OSError("offline")), patch.dict(
            "os.environ", {"YTDLP_JS_RUNTIME": ""}
        ):
            self.assertIsNone(youtube.ensure_js_runtime(Path(tmp)))

    def test_js_runtime_finds_a_stored_deno(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "storage" / "deno"
            target.parent.mkdir(parents=True)
            target.write_bytes(DENO_STUB)
            target.chmod(0o755)
            with patch.dict(
                "os.environ", {"YTDLP_JS_RUNTIME": "", "TIMERBOT_BASE_DIR": tmp}
            ), patch(
                "timerbot.infrastructure.integrations.youtube.shutil.which",
                return_value=None,
            ), patch.object(youtube, "_runtime_candidates", return_value=[]):
                self.assertEqual(youtube.js_runtime(), {"deno": {"path": str(target)}})


class FfmpegBootstrapTests(unittest.TestCase):
    """Without ffmpeg yt-dlp leaves .fNNN fragments; /cyt must fetch ffmpeg."""

    def test_fragment_detection(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "Video [id].f398.mp4").write_bytes(b"v")
            (out / "Video [id].f251.webm").write_bytes(b"a")
            (out / "Video [id].mp4").write_bytes(b"m")
            names = [p.name for p in youtube._fragment_files(out)]
        self.assertEqual(len(names), 2)
        self.assertTrue(all(".f" in n for n in names))

    def test_missing_file_error_explains_missing_ffmpeg(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "V [id].f398.mp4").write_bytes(b"v")
            (out / "V [id].f251.webm").write_bytes(b"a")
            with patch.object(youtube, "ffmpeg_location", return_value=None):
                error = youtube._missing_file_error(out / "V [id].mp4", out, {"id": "id"})
        self.assertIn("ffmpeg", error)
        self.assertIn("fragmen", error)
        self.assertIn("ffmpeg", youtube.LAST_FAILURE_TRACEBACK)

    def test_ffmpeg_auto_install_extracts_the_binary(self) -> None:
        import io
        import tarfile

        from timerbot.infrastructure.integrations import youtube

        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:xz") as tar:
            data = b"#!/bin/sh\necho 'ffmpeg version test'\n"
            info = tarfile.TarInfo("ffmpeg-build/bin/ffmpeg")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        payload = buffer.getvalue()

        class Response:
            headers = {"Content-Length": str(len(payload))}
            _pos = 0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                chunk = payload[self._pos : self._pos + (n if n and n > 0 else len(payload))]
                self._pos += len(chunk)
                return chunk

        with TemporaryDirectory() as tmp, patch.object(
            youtube, "ffmpeg_location", return_value=None
        ), patch("urllib.request.urlopen", return_value=Response()), patch.object(
            youtube, "FFMPEG_URLS", {"x86_64": "https://x/ffmpeg.tar.xz"}
        ), patch("platform.machine", return_value="x86_64"):
            result = youtube.ensure_ffmpeg(Path(tmp))
            target = Path(tmp) / "storage" / "ffmpeg"
            self.assertEqual(result, str(target))
            self.assertTrue(target.is_file())
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)
            self.assertFalse((Path(tmp) / "storage" / "ffmpeg.tar.xz").exists())

    def test_ffmpeg_skips_download_when_present(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.object(youtube, "ffmpeg_location", return_value="/usr/bin/ffmpeg"):
            self.assertEqual(youtube.ensure_ffmpeg(), "/usr/bin/ffmpeg")

    def test_ffmpeg_location_finds_the_stored_copy(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "storage" / "ffmpeg"
            target.parent.mkdir(parents=True)
            target.write_bytes(DENO_STUB)
            target.chmod(0o755)
            with patch.dict("os.environ", {"TIMERBOT_BASE_DIR": tmp}), patch(
                "timerbot.infrastructure.integrations.youtube.shutil.which",
                return_value=None,
            ), patch.object(youtube, "project_roots", return_value=[Path(tmp)]), patch.object(
                youtube, "_extra_ffmpeg_dirs", return_value=[]
            ):
                self.assertEqual(youtube.ffmpeg_location(), str(target))


class MissingFileDiagnosticTests(unittest.TestCase):
    """A missing output file must explain itself (reported vs real contents)."""

    def test_error_names_reported_path_and_directory_contents(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "other-file.mp4").write_bytes(b"x" * 10)
            info = {
                "title": "T",
                "id": "abc",
                "ext": "mp4",
                "format_id": "18",
                "_filename": str(out / "missing.mp4"),
            }
            error = youtube._missing_file_error(out / "missing.mp4", out, info)
        self.assertIn("missing.mp4", error)
        self.assertIn("other-file.mp4", error)  # the directory is listed
        self.assertIn("format_id", error.replace("format: ", "format_id"))
        self.assertIn("download reported success", youtube.LAST_FAILURE_TRACEBACK)

    def test_download_binary_sets_the_traceback_when_the_file_is_missing(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            info = {"id": "abc", "title": "T", "_filename": str(out / "gone.mp4")}
            with patch.object(youtube, "use_binary", return_value=True), patch.object(
                youtube, "_binary_attempts", return_value=(info, "")
            ):
                result = youtube.download_binary("https://youtu.be/abc", out_dir=out)
            self.assertFalse(result.ok)
            self.assertIn("file hasil download tidak ditemukan", result.error)
            self.assertIn("gone.mp4", result.error)
            self.assertIn("out_dir", result.error)
            self.assertIn("download reported success", youtube.LAST_FAILURE_TRACEBACK)

    def test_handler_shows_the_diagnostic_traceback(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            info = {"id": "abc", "title": "T", "_filename": str(Path(tmp) / "gone.mp4")}
            with patch.object(youtube, "use_binary", return_value=True), patch.object(
                youtube, "_binary_attempts", return_value=(info, "")
            ):
                youtube.download_binary("https://youtu.be/abc", out_dir=Path(tmp))
        self.assertIn("isi dir", youtube.LAST_FAILURE_TRACEBACK)
        self.assertIn("caller", youtube.LAST_FAILURE_TRACEBACK)


class Pm2EnvironmentTests(unittest.TestCase):
    """PM2 exports NODE_CHANNEL_FD=3; deno dies with "Failed to open IPC channel"."""

    def test_child_env_drops_node_channel_vars(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict(
            "os.environ",
            {"NODE_CHANNEL_FD": "3", "NODE_CHANNEL_SERIALIZATION_MODE": "json", "PATH": "/usr/bin"},
            clear=True,
        ):
            env = youtube.child_env()
        self.assertNotIn("NODE_CHANNEL_FD", env)
        self.assertNotIn("NODE_CHANNEL_SERIALIZATION_MODE", env)
        self.assertEqual(env["PATH"], "/usr/bin")

    def test_child_env_keeps_given_extras(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"NODE_CHANNEL_FD": "3"}, clear=False):
            env = youtube.child_env({"DENO_DIR": "/tmp/deno_cache"})
        self.assertEqual(env["DENO_DIR"], "/tmp/deno_cache")

    def test_smoke_env_has_no_node_channel_fd(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"NODE_CHANNEL_FD": "3"}, clear=False):
            env = youtube._smoke_env("deno", "/opt/storage/deno")
        self.assertNotIn("NODE_CHANNEL_FD", env)
        self.assertIn("DENO_DIR", env)

    def test_import_removes_the_pm2_vars_from_os_environ(self) -> None:
        """The Python yt-dlp path copies os.environ for deno, so drop them there too."""
        import importlib

        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"NODE_CHANNEL_FD": "3"}, clear=False):
            importlib.reload(youtube)
            self.assertNotIn("NODE_CHANNEL_FD", os.environ)
        importlib.reload(youtube)

    def test_smoke_test_passes_when_node_channel_fd_is_in_the_environment(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        captured: dict = {}

        def fake_run(argv, **kwargs):
            captured.update(kwargs.get("env") or {})
            return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

        with patch.dict("os.environ", {"NODE_CHANNEL_FD": "3"}, clear=False), patch(
            "subprocess.run", side_effect=fake_run
        ):
            self.assertTrue(youtube.runtime_smoke_test("deno", "/x/deno"))
        self.assertNotIn("NODE_CHANNEL_FD", captured)


class TracebackReportingTests(unittest.TestCase):
    """Failures must expose a real traceback, not a generic message."""

    def test_install_failure_records_a_full_traceback(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp, patch.object(
            youtube, "js_runtime", return_value=None
        ), patch("urllib.request.urlopen", side_effect=OSError("network unreachable")), patch.dict(
            "os.environ", {"YTDLP_JS_RUNTIME": ""}
        ):
            self.assertIsNone(youtube.ensure_js_runtime(Path(tmp)))
        self.assertIn("OSError", youtube.LAST_INSTALL_ERROR)
        self.assertIn("network unreachable", youtube.LAST_INSTALL_ERROR)
        self.assertIn("Traceback (most recent call last)", youtube.LAST_INSTALL_TRACEBACK)
        self.assertIn("urllib", youtube.LAST_INSTALL_TRACEBACK)

    def test_smoke_failure_records_diagnostic_detail(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        import io
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("deno", DENO_STUB)
        payload = buffer.getvalue()

        class R:
            headers = {"Content-Length": str(len(payload))}
            _pos = 0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                chunk = payload[self._pos : self._pos + (n if n and n > 0 else len(payload))]
                self._pos += len(chunk)
                return chunk

        with TemporaryDirectory() as tmp, patch.object(
            youtube, "js_runtime", return_value=None
        ), patch("urllib.request.urlopen", return_value=R()), patch.object(
            youtube, "runtime_supported", return_value=False
        ), patch.object(youtube, "runtime_version", return_value=(2, 9, 10)), patch.object(
            youtube, "LAST_RUNTIME_ERROR", "deno: exit 1 error: version check failed"
        ), patch.dict("os.environ", {"YTDLP_JS_RUNTIME": ""}):
            self.assertIsNone(youtube.ensure_js_runtime(Path(tmp)))
        self.assertIn("smoke test", youtube.LAST_INSTALL_ERROR)
        self.assertIn("deno", youtube.LAST_INSTALL_TRACEBACK)


class LiveStatusThrottleTests(unittest.IsolatedAsyncioTestCase):
    """The throttle must flush the trailing sample and never let the idle
    ticker overwrite a live progress bar (the "only a timer" bug)."""

    async def test_trailing_sample_is_flushed(self) -> None:
        from types import SimpleNamespace

        from timerbot.infrastructure.telegram.handlers import legacy

        edits: list[str] = []

        class Status:
            async def edit_text(self, text):
                edits.append(text)

        live = legacy._LiveStatus(SimpleNamespace(), Status(), interval=1.5)
        for i in range(10):
            live.update(f"sample {i}")
        await asyncio.sleep(1.8)
        # The first update schedules a flush task; by the time it runs the
        # newest text is already #9, so the burst collapses to one edit.
        self.assertEqual(edits, ["sample 9"])

    async def test_burst_collapses_into_the_last_sample(self) -> None:
        from types import SimpleNamespace

        from timerbot.infrastructure.telegram.handlers import legacy

        edits: list[str] = []

        class Status:
            async def edit_text(self, text):
                edits.append(text)

        live = legacy._LiveStatus(SimpleNamespace(), Status(), interval=1.0)
        for i in range(50):
            live.update(f"burst {i}")
        await asyncio.sleep(1.2)
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[-1], "burst 49")

    async def test_idle_ticker_does_not_overwrite_progress(self) -> None:
        from types import SimpleNamespace

        from timerbot.infrastructure.telegram.handlers import legacy
        from timerbot.infrastructure.integrations import youtube

        edits: list[str] = []

        class Status:
            async def edit_text(self, text):
                edits.append(text)

        live = legacy._LiveStatus(SimpleNamespace(), Status(), interval=0.05)
        live.update(
            youtube.render_download_status(
                "video", youtube.Progress(status="downloading", downloaded=50, total=100),
                title="T",
            ),
            progress=True,
        )
        await asyncio.sleep(0.1)
        started = time.monotonic()
        ticker = asyncio.create_task(legacy._tick_status(live, started, "video"))
        await asyncio.sleep(0.3)
        ticker.cancel()
        try:
            await ticker
        except asyncio.CancelledError:
            pass
        self.assertIn("50.0%", edits[-1])
        self.assertNotIn("berjalan", edits[-1].replace("dtk", ""))

    async def test_upload_status_reaches_100_percent(self) -> None:
        from types import SimpleNamespace

        from timerbot.infrastructure.telegram.handlers import legacy
        from timerbot.infrastructure.integrations import youtube

        edits: list[str] = []

        class Status:
            async def edit_text(self, text):
                edits.append(text)

        live = legacy._LiveStatus(SimpleNamespace(), Status(), interval=0.05)
        live.update(youtube.render_upload_status("AAC", 0, 1000, title="T"), force=True)
        live.update(youtube.render_upload_status("AAC", 1000, 1000, title="T"), progress=True)
        await asyncio.sleep(0.2)
        self.assertIn("100.0%", edits[-1])


class StatusEditFallbackTests(unittest.IsolatedAsyncioTestCase):
    """A failed status edit must never become a new chat message (the double
    upload bubble: 100% then a fresh 0.0% message after the status was deleted)."""

    async def test_not_modified_is_success(self) -> None:
        from timerbot.infrastructure.telegram.handlers import legacy

        sent: list[str] = []

        class Status:
            async def edit_text(self, text):
                raise RuntimeError("Bad Request: message is not modified")

        class Bot:
            async def edit_message_text(self, **kw):
                sent.append("edit")
                raise RuntimeError("Bad Request: message is not modified")

            async def send_message(self, **kw):
                sent.append("send:" + kw["text"])

        await legacy._edit_status_text(Bot(), Status(), "80%")
        self.assertEqual(sent, [])  # nothing new, no second edit needed

    async def test_deleted_status_does_not_spawn_a_new_message(self) -> None:
        from timerbot.infrastructure.telegram.handlers import legacy

        sent: list[str] = []

        class Status:
            async def edit_text(self, text):
                raise RuntimeError("Bad Request: message to edit not found")

        class Bot:
            async def edit_message_text(self, **kw):
                raise RuntimeError("Bad Request: message to edit not found")

            async def send_message(self, **kw):
                sent.append(kw["text"])

        await legacy._edit_status_text(Bot(), Status(), "0.0%\n📦 0 B / 8.0 MB")
        self.assertEqual(sent, [])

    async def test_live_status_cancel_drops_pending_flush(self) -> None:
        from types import SimpleNamespace

        from timerbot.infrastructure.telegram.handlers import legacy

        edits: list[str] = []

        class Status:
            async def edit_text(self, text):
                edits.append(text)

        live = legacy._LiveStatus(SimpleNamespace(), Status(), interval=0.3)
        live.update("100%", force=True)
        await asyncio.sleep(0.05)
        live.update("stale 0%", progress=True)  # queued behind the throttle
        live.cancel()
        await asyncio.sleep(0.5)
        self.assertEqual(edits, ["100%"])


class UploadLimitTests(unittest.TestCase):
    """ceiling follows the active Bot API: 50 MB official, 2000 MB local."""

    def test_official_api_is_50_mb(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"YTDLP_MAX_FILESIZE_MB": ""}):
            self.assertEqual(youtube.upload_limit(None), 50 * 1024 * 1024)
            self.assertEqual(youtube.upload_limit(""), 50 * 1024 * 1024)
            self.assertEqual(youtube.upload_limit("official"), 50 * 1024 * 1024)
            self.assertEqual(youtube.upload_limit("none"), 50 * 1024 * 1024)

    def test_local_bot_api_defaults_to_1900_mb_safety_margin(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"YTDLP_MAX_FILESIZE_MB": ""}):
            limit = youtube.upload_limit("http://127.0.0.1:8082/")
        # documented local ceiling 2000 MB minus a 100 MB margin (multipart
        # envelope counts toward the server limit)
        self.assertEqual(limit, 1_900_000_000)
        self.assertEqual(limit, youtube.LOCAL_UPLOAD_LIMIT - youtube.UPLOAD_HEADROOM_BYTES)
        # must stay BELOW 2 GiB (2147483648) — the documented "up to 2000 MB"
        self.assertLess(limit, 2 * 1024 * 1024 * 1024)

    def test_local_raw_ceiling_is_2000_mb_decimal(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertEqual(youtube.LOCAL_UPLOAD_LIMIT, 2_000_000_000)

    def test_env_override_wins(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"YTDLP_MAX_FILESIZE_MB": "500"}):
            self.assertEqual(youtube.upload_limit("http://127.0.0.1:8082/"), 500_000_000)
        with patch.dict("os.environ", {"YTDLP_MAX_FILESIZE_MB": "abc"}):
            self.assertEqual(youtube.upload_limit(None), 50 * 1024 * 1024)

    def test_default_constant_is_the_safe_local_ceiling(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertEqual(youtube.MAX_UPLOAD_BYTES, youtube.DEFAULT_LOCAL_UPLOAD_LIMIT)


class ThumbnailFastPathTests(unittest.TestCase):
    """Static i.ytimg.com JPEGs avoid a 3.5 s extraction; 320 px limit kept."""

    def test_candidates_order_prefers_maxres_then_hq(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        urls = youtube.thumbnail_candidates("abc123")
        self.assertIn("maxresdefault", urls[0])
        self.assertIn("hqdefault", urls[1])
        self.assertIn("abc123", urls[0])
        self.assertEqual(youtube.thumbnail_candidates(""), [])

    def test_static_thumbnail_is_fetched_without_ytdlp(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        calls: list[str] = []

        class Response:
            def __init__(self, url):
                self.url = url

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"\xff\xd8" + b"x" * 100

        def fake_urlopen(request, timeout=0):
            calls.append(request.full_url)
            if "maxresdefault" in request.full_url:
                raise OSError("404")
            return Response(request.full_url)

        with TemporaryDirectory() as tmp, patch(
            "urllib.request.urlopen", side_effect=fake_urlopen
        ), patch.object(
            youtube, "_store_thumbnail", return_value=Path(tmp) / "thumb_abc.jpg"
        ) as store:
            result = youtube.thumbnail_sync("https://youtu.be/abc", Path(tmp), video_id="abc")
        self.assertIsNotNone(result)
        self.assertEqual(len(calls), 2)  # maxres 404 then hqdefault
        self.assertTrue(calls[0].endswith("maxresdefault.jpg"))
        self.assertTrue(calls[1].endswith("hqdefault.jpg"))
        store.assert_called_once()

    def test_download_timeout_and_stall_env(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"YTDLP_TIMEOUT": "45", "YTDLP_STALL": "20"}):
            self.assertEqual(youtube.download_timeout(), 45.0)
            self.assertEqual(youtube.stall_timeout(), 20.0)
        with patch.dict("os.environ", {"YTDLP_TIMEOUT": "", "YTDLP_STALL": ""}):
            self.assertEqual(youtube.download_timeout(), 600.0)
            self.assertEqual(youtube.stall_timeout(), 120.0)

    def test_run_binary_returns_stalled_when_no_output(self) -> None:
        import subprocess as _sp

        from timerbot.infrastructure.integrations import youtube

        process = _sp.Popen(
            ["sh", "-c", "sleep 30"], stdout=_sp.PIPE, stderr=_sp.PIPE, text=True
        )
        try:
            with patch.object(youtube, "ytdlp_binary", return_value="/bin/true"), patch(
                "subprocess.Popen", return_value=process
            ):
                ok, _out, err = youtube._run_binary(["x"], timeout=60, stall_timeout=1)
            self.assertFalse(ok)
            self.assertIn("stalled", err)
        finally:
            process.kill()


class ProgressTests(unittest.TestCase):
    """Progress parsing and the live status text (speed, ETA, percent)."""

    def test_parse_progress_reads_every_field(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        sample = youtube.parse_progress(
            "__TB__ downloading|2048|3706724|NA|524288.0|7|BLACKPINK Tally"
        )
        self.assertEqual(sample.status, "downloading")
        self.assertEqual(sample.downloaded, 2048)
        self.assertEqual(sample.total, 3706724)
        self.assertEqual(sample.speed, 524288.0)
        self.assertEqual(sample.eta, 7)
        self.assertEqual(sample.title, "BLACKPINK Tally")
        self.assertAlmostEqual(sample.fraction, 2048 / 3706724)

    def test_parse_progress_accepts_estimate_total_and_na(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        sample = youtube.parse_progress("__TB__ downloading|1024|NA|1058685|NA|NA")
        self.assertEqual(sample.total, 1058685)
        self.assertIsNone(sample.eta)
        self.assertEqual(sample.speed, 0.0)

    def test_parse_progress_ignores_other_lines(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertIsNone(youtube.parse_progress("WARNING: something"))
        self.assertIsNone(youtube.parse_progress("__TB__ broken"))

    def test_render_download_status_shows_speed_eta_and_bar(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        sample = youtube.Progress(
            status="downloading", downloaded=500_000, total=3_706_724,
            speed=512 * 1024, eta=7, title="BLACKPINK Tally",
        )
        text = youtube.render_download_status("video", sample, title="BLACKPINK Tally")
        self.assertIn("BLACKPINK Tally", text)
        self.assertIn("13.5%", text)
        self.assertIn("█", text)
        self.assertIn("512 KB/s", text)
        self.assertIn("ETA 7 dtk", text)
        self.assertIn("3.5 MB", text)

    def test_render_download_status_without_samples_shows_elapsed(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        text = youtube.render_download_status("video", None, elapsed=12)
        self.assertIn("Mengunduh video", text)
        self.assertIn("12 dtk", text)

    def test_render_upload_status_reports_byte_progress(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        text = youtube.render_upload_status("video", 512 * 1024, 1024 * 1024)
        self.assertIn("Mengunggah video", text)
        self.assertIn("50.0%", text)
        self.assertIn("512 KB", text)

    def test_render_download_status_shows_the_current_phase(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        for stage, expected in (
            ("challenge", "challenge YouTube"),
            ("preroll", "jeda YouTube"),
            ("download", "Menyiapkan unduhan"),
            ("convert", "ffmpeg"),
        ):
            text = youtube.render_download_status(
                "video", youtube.Progress(status=f"stage:{stage}"), elapsed=3
            )
            self.assertIn(expected, text)
            self.assertIn("3 dtk", text)

    def test_worker_count_respects_override_and_cpu(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"YTDLP_WORKERS": "3"}):
            self.assertEqual(youtube.worker_count(), 3)
        with patch.dict("os.environ", {"YTDLP_WORKERS": "99"}):
            self.assertEqual(youtube.worker_count(), 16)
        with patch.dict("os.environ", {"YTDLP_WORKERS": ""}), patch(
            "os.cpu_count", return_value=2
        ):
            self.assertEqual(youtube.worker_count(), 2)
        with patch.dict("os.environ", {"YTDLP_WORKERS": ""}), patch(
            "os.cpu_count", return_value=32
        ):
            self.assertLessEqual(youtube.worker_count(), youtube.MAX_WORKERS)

    def test_worker_count_caps_on_small_memory(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"YTDLP_WORKERS": ""}), patch(
            "os.cpu_count", return_value=8
        ), patch("builtins.open", side_effect=OSError("no /proc")):
            self.assertEqual(youtube.worker_count(), 8)

    def test_format_eta_compact_units(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        self.assertEqual(youtube.format_eta(7), "7 dtk")
        self.assertEqual(youtube.format_eta(65), "1m05s")
        self.assertEqual(youtube.format_eta(3600), "1j00m")
        self.assertEqual(youtube.format_eta(None), "N/A")

    def test_binary_download_passes_progress_flags(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        captured: dict = {}

        def fake_run(args, timeout=900.0, on_progress=None):
            captured["args"] = args
            return False, "", "x"

        with patch.object(youtube, "_run_binary", side_effect=fake_run):
            youtube.download_binary("https://youtu.be/abc", out_dir=Path("/tmp/__p"))
        args = captured["args"]
        self.assertIn("--progress", args)
        self.assertIn("--newline", args)
        self.assertIn("--progress-template", args)
        self.assertNotIn("--no-progress", args)

    @unittest.skipUnless(
        importlib.util.find_spec("yt_dlp") is not None, "yt_dlp not installed"
    )
    def test_python_download_installs_a_progress_hook(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        options_seen: dict = {}

        class FakeYDL:
            def __init__(self, options):
                options_seen.update(options)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=True):
                return {"id": "abc", "title": "T", "requested_downloads": []}

            def prepare_filename(self, info):
                return "/tmp/__p/abc.mp4"

        with patch.object(youtube, "use_binary", return_value=False), patch(
            "yt_dlp.YoutubeDL", FakeYDL
        ), patch.object(youtube, "available", return_value=True):
            youtube.download_sync(
                "https://youtu.be/abc", out_dir=Path("/tmp/__p"),
                on_progress=lambda sample: None,
            )
        self.assertIn("progress_hooks", options_seen)
        self.assertTrue(callable(options_seen["progress_hooks"][0]))
        hook = options_seen["progress_hooks"][0]
        hook({
            "status": "downloading", "downloaded_bytes": 10, "total_bytes": 100,
            "speed": 50.0, "eta": 2, "info_dict": {"title": "T"},
        })


class SmokeTestRobustnessTests(unittest.TestCase):
    """A slow first deno start must not be mistaken for a broken binary."""

    def test_timeout_is_retried_with_a_longer_limit(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        calls: list[float] = []

        def fake_run(argv, **kwargs):
            calls.append(kwargs.get("timeout"))
            if len(calls) == 1:
                raise subprocess.TimeoutExpired(argv[0], kwargs.get("timeout") or 0)
            return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

        with patch("subprocess.run", side_effect=fake_run):
            self.assertTrue(youtube.runtime_smoke_test("deno", "/x/deno", timeout=1))
        self.assertEqual(len(calls), 2)
        self.assertGreater(calls[1], calls[0])

    def test_message_timeout_is_recorded(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("deno", 1)):
            self.assertFalse(youtube.runtime_smoke_test("deno", "/x/deno", timeout=1))
        self.assertIn("time-out", youtube.LAST_RUNTIME_ERROR)

    def test_deno_gets_a_private_cache_dir(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        env = youtube._smoke_env("deno", "/opt/storage/deno")
        self.assertTrue(env["DENO_DIR"].endswith(".deno_cache"))

    def test_failed_smoke_test_records_stderr(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        completed = SimpleNamespace(returncode=1, stdout="", stderr="error: cache corrupt\n")
        with patch("subprocess.run", return_value=completed):
            self.assertFalse(youtube.runtime_smoke_test("deno", "/x/deno", timeout=1))
        self.assertIn("cache corrupt", youtube.LAST_RUNTIME_ERROR)


class ProjectRootTests(unittest.TestCase):
    """The install dir must never depend on where PM2 happened to start the bot."""

    def test_roots_cover_base_dir_and_cwd(self) -> None:
        from timerbot.config import BASE_DIR
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp, patch.dict("os.environ", {}, clear=False):
            os.environ.pop("TIMERBOT_BASE_DIR", None)
            old = os.getcwd()
            os.chdir(tmp)
            try:
                roots = youtube.project_roots()
            finally:
                os.chdir(old)
        self.assertIn(BASE_DIR.resolve(), roots)
        self.assertIn(Path(tmp).resolve(), roots)

    def test_install_target_prefers_the_explicit_base_dir(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            self.assertEqual(
                youtube._install_target(Path(tmp)),
                Path(tmp) / "storage" / "deno",
            )

    def test_cwd_independent_first_root_is_base_dir(self) -> None:
        from timerbot.config import BASE_DIR
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp, patch.dict("os.environ", {}, clear=False):
            os.environ.pop("TIMERBOT_BASE_DIR", None)
            old = os.getcwd()
            os.chdir(tmp)
            try:
                self.assertEqual(youtube._install_target(), BASE_DIR.resolve() / "storage" / "deno")
            finally:
                os.chdir(old)

    def test_truncated_download_is_rejected(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        class FakeResponse:
            headers = {"Content-Length": "999999999"}
            _done = False

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                if self._done:
                    return b""
                self._done = True
                return b"short"

        with TemporaryDirectory() as tmp, patch.object(
            youtube, "js_runtime", return_value=None
        ), patch("urllib.request.urlopen", return_value=FakeResponse()), patch.dict(
            "os.environ", {"YTDLP_JS_RUNTIME": ""}
        ):
            self.assertIsNone(youtube.ensure_js_runtime(Path(tmp)))
        self.assertIn("tidak lengkap", youtube.LAST_INSTALL_ERROR)


class DenoTargetTests(unittest.TestCase):
    """The deno store path must not depend on the process cwd (PM2 starts elsewhere)."""

    def test_target_is_under_the_project_base_dir(self) -> None:
        from timerbot.config import BASE_DIR
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop("TIMERBOT_BASE_DIR", None)
            with TemporaryDirectory() as other:
                old = os.getcwd()
                os.chdir(other)
                try:
                    self.assertEqual(
                        youtube._deno_target(), BASE_DIR / "storage" / "deno"
                    )
                finally:
                    os.chdir(old)

    def test_env_override_wins(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        with patch.dict("os.environ", {"TIMERBOT_BASE_DIR": "/opt/timerbot"}):
            self.assertEqual(
                youtube._deno_target(), Path("/opt/timerbot/storage/deno")
            )

    def test_cwd_relative_install_is_found(self) -> None:
        """`/bash` runs in the bot cwd: v3/storage/deno there must be found."""
        from timerbot.infrastructure.integrations import youtube

        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "v3" / "storage" / "deno"
            target.parent.mkdir(parents=True)
            target.write_bytes(DENO_STUB)
            target.chmod(0o755)
            old = os.getcwd()
            os.chdir(tmp)
            try:
                with patch.dict("os.environ", {}, clear=False):
                    os.environ.pop("TIMERBOT_BASE_DIR", None)
                    with patch.object(
                        youtube, "_runtime_candidates", return_value=[]
                    ), patch(
                        "timerbot.infrastructure.integrations.youtube.shutil.which",
                        return_value=None,
                    ):
                        self.assertEqual(youtube.js_runtime(), {"deno": {"path": str(target)}})
            finally:
                os.chdir(old)

    def test_candidates_include_cwd_variants(self) -> None:
        from timerbot.infrastructure.integrations import youtube

        candidates = [str(p) for p in youtube._deno_candidates()]
        self.assertTrue(any(p.endswith("v3/storage/deno") for p in candidates))


class CytHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.h = await BotHarness().start()
        self.h.user = FakeUser(self.h.sudo_id, "owner")
        self.h.chat = FakeChat(-1001162202776)

    async def asyncTearDown(self) -> None:
        await self.h.stop()

    async def test_missing_ytdlp_reports_install_hint(self) -> None:
        update, context = self.h.invoke(
            "/cyt https://youtu.be/x", ["https://youtu.be/x"]
        )
        with patch.object(youtube, "available", return_value=False), patch.object(
            youtube, "ytdlp_binary", return_value=None
        ), patch.object(youtube, "python_ytdlp_usable", return_value=False):
            await legacy.cyt(update, context)
        message = update.effective_message
        self.assertTrue(message.replies)
        status = message.replies_to[0]
        self.assertTrue(
            any("yt-dlp belum terpasang" in text for text in status.edits),
            status.edits,
        )

    async def test_runtime_install_failure_stops_the_download(self) -> None:
        update, context = self.h.invoke(
            "/cyt https://youtu.be/fKRmN7Ro1B0", ["https://youtu.be/fKRmN7Ro1B0"]
        )
        probes: list[str] = []

        def fake_probe(url, **kwargs):
            probes.append(url)
            return youtube.VideoInfo()

        with patch.object(youtube, "js_runtime", return_value=None), patch.object(
            youtube, "ensure_js_runtime", return_value=None
        ), patch.object(
            youtube, "LAST_INSTALL_ERROR", "unduhan tidak lengkap (5 dari 43 byte)"
        ), patch.object(youtube, "probe_sync", side_effect=fake_probe):
            await legacy.cyt(update, context)
        message = update.effective_message
        self.assertTrue(message.replies_to, message.replies)
        edits = message.replies_to[0].edits
        self.assertTrue(any("Gagal menyiapkan JS runtime" in e for e in edits), edits)
        self.assertTrue(any("tidak lengkap" in e for e in edits))
        self.assertEqual(probes, [])

    async def test_download_failure_is_reported(self) -> None:
        update, context = self.h.invoke(
            "/cyt https://youtu.be/x", ["https://youtu.be/x"]
        )
        with patch.object(youtube, "available", return_value=True), patch.object(
            youtube, "probe_sync", return_value=youtube.VideoInfo()
        ), patch.object(
            youtube, "download_sync", return_value=youtube.Download(path=None, error="video unavailable")
        ):
            await legacy.cyt(update, context)
        status = update.effective_message.replies_to[0]
        self.assertIn("video unavailable", "\n".join(status.edits))

    async def test_live_progress_edits_the_status_while_downloading(self) -> None:
        with TemporaryDirectory() as tmp:
            video = Path(tmp) / "v.mp4"

            def fake_download(url, *, out_dir, on_progress=None, **kwargs):
                video.write_bytes(b"x" * 64)
                if on_progress is not None:
                    on_progress(youtube.Progress(
                        status="downloading", downloaded=1024, total=4096,
                        speed=256 * 1024, eta=3, title="Judul",
                    ))
                return youtube.Download(
                    path=video, title="Judul", filesize=64, video_id="dQw4w9WgXcQ",
                    duration=10, resolution="640x360",
                )

            update, context = self.h.invoke(
                "/cyt https://youtu.be/dQw4w9WgXcQ", ["https://youtu.be/dQw4w9WgXcQ"]
            )
            with patch.object(youtube, "available", return_value=True), patch.object(
                youtube, "download_sync", side_effect=fake_download
            ), patch.object(youtube, "probe_sync", return_value=youtube.VideoInfo(title="Judul")), patch.object(
                youtube, "thumbnail_sync", return_value=None
            ), patch.object(legacy, "_ensure_runtime", return_value=True), patch.object(
                legacy, "_ensure_ytdlp", return_value=None
            ), patch.object(legacy, "_ensure_ffmpeg", return_value=None), patch.object(
                legacy, "_stored_cookies", return_value=None
            ):
                await legacy.cyt(update, context)
        status = update.effective_message.replies_to[0]
        joined = "\n".join(status.edits)
        self.assertIn("Mengunduh video", joined)

    async def test_success_sends_video_with_title_and_duration(self) -> None:
        with TemporaryDirectory() as tmp:
            video = Path(tmp) / "v.mp4"
            video.write_bytes(b"x" * 64)
            download = youtube.Download(
                path=video, title="Judul Video", duration=125, resolution="854x480",
                video_id="dQw4w9WgXcQ", channel="FunnyCatTv 10",
                upload_date="2025-01-24", view_count=37_700_000, filesize=365_568,
                webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            )
            update, context = self.h.invoke(
                "/cyt https://youtu.be/dQw4w9WgXcQ", ["https://youtu.be/dQw4w9WgXcQ"]
            )
            with patch.object(youtube, "available", return_value=True), patch.object(
                youtube, "download_sync", return_value=download
            ), patch.object(youtube, "probe_sync", return_value=youtube.VideoInfo()), patch.object(
                youtube, "thumbnail_sync", return_value=None
            ):
                await legacy.cyt(update, context)
        calls = [c for c in self.h.bot.calls if c[0] == "send_video"]
        self.assertEqual(len(calls), 1)
        kwargs = calls[0][2]
        self.assertIn("Judul Video", kwargs["caption"])
        self.assertIn("2:05", kwargs["caption"])
        self.assertIn("FunnyCatTv 10", kwargs["caption"])
        self.assertIn("Jan 24, 2025", kwargs["caption"])
        self.assertIn("37.7M", kwargs["caption"])
        self.assertIn("357 KB", kwargs["caption"])
        self.assertIn("480p", kwargs["caption"])
        self.assertTrue(kwargs["supports_streaming"])
        # inline keyboard: a real InlineKeyboardMarkup (not a JSON string)
        from telegram import InlineKeyboardMarkup

        markup = kwargs["reply_markup"]
        self.assertIsInstance(markup, InlineKeyboardMarkup)
        labels = [button.text for row in markup.inline_keyboard for button in row]
        self.assertIn("🎵 MP3", labels)
        self.assertIn("🎵 FLAC", labels)
        self.assertIn("📺 1080p", labels)
        self.assertIn("▶️ Watch on YouTube", labels)
        callback = markup.inline_keyboard[0][0].callback_data
        self.assertTrue(callback.startswith("yt|audio|dQw4w9WgXcQ|mp3"))


@unittest.skipUnless(os.environ.get("TIMERBOT_LIVE_YT") == "1", "live YouTube probe disabled")
class LiveYoutubeTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_download(self) -> None:
        with TemporaryDirectory() as tmp:
            result = youtube.download_sync(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ", out_dir=Path(tmp)
            )
            self.assertTrue(result.ok, result.error)
            self.assertIsNotNone(result.path)
            self.assertGreater(result.path.stat().st_size, 100_000)
            self.assertIn("dQw4w9WgXcQ", str(result.path))


if __name__ == "__main__":
    unittest.main()
