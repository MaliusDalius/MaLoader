"""Tests for TerminalStatusDisplay, silent downloader mode, CLI subcommands, and interactive TUI."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cli import cmd_download, cmd_info, cmd_merge, cmd_search, parse_episode_selection
from src.config import AppConfig
from src.downloader import DownloaderStatus, download_stream
from src.main import build_parser, config_from_args
from src.pipeline import EpisodePipeline
from src.terminal_ui import TerminalStatusDisplay, format_episode_label
from src.tui import MaLoaderTUI
from tools.merger.mkv_merger.tools import find_tool


class TerminalStatusDisplayTests(unittest.TestCase):
    def test_single_line_inplace_updates_and_clean_finish(self) -> None:
        buf = io.StringIO()
        display = TerminalStatusDisplay(
            stream=buf,
            use_ansi=True,
            use_color=False,
            width=90,
            min_refresh_interval=0.0,
        )
        display.begin_episode("Attack on Titan S01E01", index=1, total=3)
        display.update(25.0, "GerDub (VOE): 25.0 % · 2.5 MiB/s", stage="Download")
        display.update(75.0, "GerDub (VOE): 75.0 % · 3.1 MiB/s", stage="Download")
        # Before finishing, zero newlines must have been emitted!
        self.assertEqual(buf.getvalue().count("\n"), 0, repr(buf.getvalue()))
        self.assertIn("\r", buf.getvalue())

        display.finish_episode(True, "Done: S01E01.mkv")
        out = buf.getvalue()
        self.assertEqual(out.count("\n"), 1, repr(out))
        self.assertIn("[OK]", out)
        self.assertIn("Attack on Titan S01E01", out)
        self.assertIn("Done: S01E01.mkv", out)

    def test_strict_width_truncation_prevents_wrapping(self) -> None:
        buf = io.StringIO()
        width = 60
        display = TerminalStatusDisplay(
            stream=buf,
            use_ansi=True,
            use_color=False,
            width=width,
            min_refresh_interval=0.0,
        )
        display.begin_episode("A Very Long Anime Series Title That Exceeds Terminal Width S01E01", index=1, total=10)
        display.update(50.0, "Downloading huge HLS fragment 500/1000 at 12.3 MiB/s ETA 03:45", stage="Download")
        for segment in buf.getvalue().split("\r"):
            if not segment:
                continue
            cleaned = segment.replace("\x1b[K", "")
            self.assertLessEqual(len(cleaned), width - 1, f"Line wrapped ({len(cleaned)} >= {width}): {cleaned!r}")

    def test_non_tty_milestone_mode_without_carriage_return(self) -> None:
        buf = io.StringIO()
        display = TerminalStatusDisplay(
            stream=buf,
            use_ansi=False,
            use_color=False,
            width=100,
        )
        display.begin_episode("Demo S01E01", index=1, total=2)
        display.update(10.0, "Downloading", stage="Download")
        display.update(12.0, "Downloading", stage="Download")  # same bucket & stage -> skipped
        display.update(55.0, "Downloading", stage="Download")  # new 25% bucket -> emitted
        display.finish_episode(False, "Failed: timeout")
        out = buf.getvalue()
        self.assertNotIn("\r", out)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertGreaterEqual(len(lines), 3)
        self.assertIn("[ERR]", lines[-1])
        self.assertIn("Failed: timeout", lines[-1])

    def test_format_episode_label(self) -> None:
        self.assertEqual(
            format_episode_label("https://x/ep/1", {"anime": "Naruto", "seasonKey": "1", "episode": 3}),
            "Naruto S01E03",
        )
        self.assertEqual(
            format_episode_label("https://x/ep/1", {"slug": "akira", "seasonKey": "filme", "episode": 1}),
            "akira Movie_01",
        )
        self.assertEqual(
            format_episode_label("https://aniworld.to/anime/demo/staffel-1/episode-5", None),
            "staffel-1 episode-5",
        )


class DownloaderSilenceTests(unittest.TestCase):
    def test_yt_dlp_quiet_options_respect_verbose(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_file = tmp_path / "video.mp4"
            raw_file.write_bytes(b"fake")
            out_file = tmp_path / "out.mkv"
            captured_opts: list[dict] = []

            class FakeYDL:
                def __init__(self, opts):
                    captured_opts.append(opts)

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def extract_info(self, _url, download=False):
                    return {"requested_downloads": [{"filepath": str(raw_file)}]}

            status = DownloaderStatus(
                available_backend="yt-dlp (Python API)",
                yt_dlp_python=True,
                yt_dlp_cli=None,
                ffmpeg_path=None,
            )
            fake_yt_dlp = types.SimpleNamespace(YoutubeDL=FakeYDL)
            with (
                mock.patch("src.downloader.detect_downloader_status", return_value=status),
                mock.patch.dict(sys.modules, {"yt_dlp": fake_yt_dlp}),
            ):
                download_stream(
                    "https://cdn.example.com/a.m3u8",
                    out_file,
                    config=AppConfig(downloader_backend="yt-dlp", verbose=False),
                )
                raw_file.write_bytes(b"fake")
                download_stream(
                    "https://cdn.example.com/a.m3u8",
                    out_file,
                    config=AppConfig(downloader_backend="yt-dlp", verbose=True),
                )

            self.assertTrue(captured_opts[0].get("quiet"))
            self.assertTrue(captured_opts[0].get("no_warnings"))
            self.assertTrue(captured_opts[0].get("noprogress"))
            self.assertIsNotNone(captured_opts[0].get("logger"))
            # Silent logger swallows messages without raising
            captured_opts[0]["logger"].info("noisy")
            captured_opts[0]["logger"].warning("warn")
            captured_opts[0]["logger"].error("err")

            self.assertNotIn("quiet", captured_opts[1])
            self.assertNotIn("logger", captured_opts[1])


class CliTests(unittest.TestCase):
    def test_parse_episode_selection(self) -> None:
        avail = [1, 2, 3, 4, 5, 6]
        self.assertEqual(parse_episode_selection(None, avail), avail)
        self.assertEqual(parse_episode_selection("all", avail), avail)
        self.assertEqual(parse_episode_selection("1,3-5,3", avail), [1, 3, 4, 5])
        self.assertEqual(parse_episode_selection("5-", avail), [5, 6])
        self.assertEqual(parse_episode_selection("-2", avail), [1, 2])
        with self.assertRaises(ValueError):
            parse_episode_selection("5-2", avail)
        with self.assertRaises(ValueError):
            parse_episode_selection("abc", avail)

    def test_parser_backward_compat_and_flag_placement(self) -> None:
        parser = build_parser()
        # Legacy root flags without subcommand
        args_root = parser.parse_args(["--no-browser", "-o", "custom_out", "--verbose", "--check"])
        self.assertIsNone(args_root.command)
        self.assertTrue(args_root.check)
        cfg_root = config_from_args(args_root)
        self.assertFalse(cfg_root.open_browser)
        self.assertEqual(cfg_root.download_dir, Path("custom_out"))
        self.assertTrue(cfg_root.verbose)

        # Flags BEFORE subcommand
        args_pre = parser.parse_args(["--quiet", "--lang", "de", "download", "demo-slug", "-s", "1", "-e", "1-2"])
        self.assertEqual(args_pre.command, "download")
        self.assertTrue(args_pre.quiet)
        self.assertEqual(args_pre.lang, "de")
        self.assertEqual(args_pre.targets, ["demo-slug"])

        # Flags AFTER subcommand must not be clobbered by defaults
        args_post = parser.parse_args(["download", "demo-slug", "--quiet", "--verbose", "-o", "after_out"])
        self.assertTrue(args_post.quiet)
        self.assertTrue(args_post.verbose)
        self.assertEqual(config_from_args(args_post).download_dir, Path("after_out"))

        # Merge -l/--lang must NOT collide with root --lang
        args_merge = parser.parse_args(
            ["--lang", "de", "merge", "a.mkv", "b.mkv", "-l", "ger", "-l", "jpn", "-o", "out.mkv"]
        )
        self.assertEqual(args_merge.command, "merge")
        self.assertEqual(args_merge.lang, ["ger", "jpn"])

    def test_cmd_search_and_info_text_and_json(self) -> None:
        fake_client = mock.MagicMock()
        fake_client.search.return_value = {
            "query": "naruto",
            "results": [{"slug": "naruto", "title": "Naruto", "year": "2002"}],
        }
        fake_client.get_series.return_value = {
            "slug": "naruto",
            "title": "Naruto",
            "years": "2002–2007",
            "genres": ["Action"],
            "seasons": [1],
            "has_movies": False,
            "initial_season_key": "1",
            "initial_season": {
                "season": "1",
                "label": "Season 1",
                "episodes": [
                    {
                        "number": 1,
                        "url": "https://aniworld.to/anime/naruto/staffel-1/episode-1",
                        "title_de": "Folge 1",
                        "languages": [{"code": "ger-dub", "label": "GerDub"}],
                    }
                ],
            },
        }
        cfg = AppConfig()
        parser = build_parser()

        out_s = io.StringIO()
        rc = cmd_search(parser.parse_args(["search", "naruto"]), cfg, client=fake_client, out=out_s)
        self.assertEqual(rc, 0)
        self.assertIn("Naruto (2002)", out_s.getvalue())

        out_ij = io.StringIO()
        rc_ij = cmd_info(parser.parse_args(["info", "naruto", "--json"]), cfg, client=fake_client, out=out_ij)
        self.assertEqual(rc_ij, 0)
        parsed = json.loads(out_ij.getvalue())
        self.assertEqual(parsed["series"]["slug"], "naruto")
        self.assertEqual(len(parsed["season"]["episodes"]), 1)

    def test_cmd_download_uses_single_line_progress_bar(self) -> None:
        fake_client = mock.MagicMock()
        buf = io.StringIO()
        display = TerminalStatusDisplay(stream=buf, use_ansi=True, use_color=False, width=100, min_refresh_interval=0.0)
        pipeline = EpisodePipeline(AppConfig(), terminal_display=display)

        def fake_run(_url, item, _cfg, _lang, report):
            report(50.0, "Downloading...", stage="Download")
            return {"ok": True, "message": f"Saved {item['url'].rsplit('/', 1)[-1]}.mkv"}

        parser = build_parser()
        args = parser.parse_args(
            [
                "download",
                "https://aniworld.to/anime/demo/staffel-1/episode-1",
                "https://aniworld.to/anime/demo/staffel-1/episode-2",
            ]
        )
        with mock.patch.object(pipeline, "_run_episode", side_effect=fake_run):
            rc = cmd_download(args, AppConfig(), client=fake_client, pipeline=pipeline, display=display, out=buf)

        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("\r", out)
        self.assertIn("[OK]", out)
        self.assertIn("Done: 2/2, Failed: 0", out)

    @unittest.skipUnless(
        find_tool("ffmpeg") is not None and find_tool("ffprobe") is not None,
        "FFmpeg and FFprobe required",
    )
    def test_cmd_merge_real_ffmpeg(self) -> None:
        ffmpeg = find_tool("ffmpeg")
        assert ffmpeg is not None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "a.mkv"
            b = root / "b.mkv"
            out_mkv = root / "merged.mkv"
            for path, size, freq in ((a, "640x360", 440), (b, "1280x720", 880)):
                subprocess.run(
                    [
                        str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", f"testsrc=duration=0.5:size={size}:rate=24",
                        "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=0.5",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", str(path),
                    ],
                    check=True,
                )

            cfg = AppConfig(download_dir=root, temp_dir=root / ".tmp", merger_backend="ffmpeg")
            parser = build_parser()
            args = parser.parse_args(
                ["merge", str(a), str(b), "-l", "ger", "-l", "jpn", "--default-index", "1", "-o", str(out_mkv)]
            )
            out_buf = io.StringIO()
            rc = cmd_merge(args, cfg, out=out_buf)
            self.assertEqual(rc, 0, out_buf.getvalue())
            self.assertTrue(out_mkv.is_file())


class TuiTests(unittest.TestCase):
    def test_scripted_tui_search_queue_settings_and_exit(self) -> None:
        fake_client = mock.MagicMock()
        fake_client.search.return_value = {
            "results": [{"slug": "demo", "title": "Demo Anime", "year": "2025"}]
        }
        fake_client.get_series.return_value = {
            "slug": "demo",
            "title": "Demo Anime",
            "seasons": [1],
            "has_movies": False,
            "initial_season_key": "1",
            "initial_season": {
                "season": "1",
                "label": "Season 1",
                "episodes": [
                    {
                        "number": 1,
                        "url": "https://aniworld.to/anime/demo/staffel-1/episode-1",
                        "title_de": "Ep 1",
                        "languages": [{"code": "ger-dub", "label": "GerDub"}],
                    },
                    {
                        "number": 2,
                        "url": "https://aniworld.to/anime/demo/staffel-1/episode-2",
                        "title_de": "Ep 2",
                        "languages": [{"code": "ger-dub", "label": "GerDub"}],
                    },
                ],
            },
        }
        answers = iter([
            "1",      # Search / Browse
            "1",      # Search by title
            "demo",   # Query
            "1",      # Pick anime #1
            "1",      # Season 1
            "1",      # Episode 1 only
            "3",      # Queue menu
            "s",      # Start queue
            "0",      # Back from queue
            "5",      # Settings
            "2",      # Toggle organize_folders
            "false",  # New value
            "0",      # Back from settings
            "0",      # Exit
        ])
        out = io.StringIO()
        display = TerminalStatusDisplay(stream=out, use_ansi=False, use_color=False, width=100)
        pipeline = EpisodePipeline(AppConfig(), terminal_display=display)
        tui = MaLoaderTUI(
            AppConfig(),
            client=fake_client,
            pipeline=pipeline,
            display=display,
            input_fn=lambda _p: next(answers),
            out=out,
        )
        with mock.patch.object(
            pipeline,
            "_run_episode",
            return_value={"ok": True, "message": "Downloaded Demo S01E01.mkv"},
        ):
            rc = tui.run()

        self.assertEqual(rc, 0)
        self.assertFalse(pipeline.config.organize_folders)
        text = out.getvalue()
        self.assertIn("Added 1 episode(s) to queue", text)
        self.assertIn("Done: 1/1, Failed: 0", text)
        self.assertIn("Updated organize_folders.", text)

    def test_tui_exits_cleanly_on_eof(self) -> None:
        out = io.StringIO()

        def raise_eof(_p: str) -> str:
            raise EOFError

        tui = MaLoaderTUI(AppConfig(), input_fn=raise_eof, out=out)
        self.assertEqual(tui.run(), 0)


if __name__ == "__main__":
    unittest.main()
