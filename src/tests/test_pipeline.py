"""Comprehensive tests for src/ resolver, extractor bridge, downloader, merger, and pipeline."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from i18n import AppError
from src.config import PROJECT_ROOT as SRC_PROJECT_ROOT
from src.config import AppConfig, build_episode_output_path, sanitize_filename
from src.downloader import DownloaderStatus, download_stream, extract_yt_dlp_progress
from src.extractor_bridge import ExtractedStream, ExtractionSummary, extract_streams_for_languages
from src.main import create_ui_app
from src.pipeline import EpisodePipeline
from src.resolver import (
    EpisodeSources,
    HosterCandidate,
    parse_episode_hosters_html,
    resolve_episode_sources,
    select_target_languages,
)
from tools.merger.mkv_merger.tools import find_tool
from tools.ui import DEFAULT_SETTINGS
from tools.ui.aniworld_client import AniworldBlockedError

SAMPLE_LEGACY_EPISODE_HTML = """
<!DOCTYPE html>
<html>
<body>
  <div class="changeLanguageBox">
    <img data-lang-key="1" src="/public/img/german.svg" title="Deutsch" alt="Deutsch">
    <img data-lang-key="3" src="/public/img/japanese-german.svg" title="Mit deutschen Untertiteln" alt="GerSub">
  </div>
  <ul class="row">
    <li class="col-md-3" data-lang-key="1" data-link-target="/redirect/111">
      <div><a class="watchEpisode" href="/redirect/111"><h4>Vidoza</h4></a></div>
    </li>
    <li class="col-md-3" data-lang-key="1" data-link-target="/redirect/222">
      <div><a class="watchEpisode" href="/redirect/222"><h4>VOE</h4></a></div>
    </li>
    <li class="col-md-3" data-lang-key="3" data-link-target="/redirect/333">
      <div><a class="watchEpisode" href="/redirect/333"><h4>Vidmoly</h4></a></div>
    </li>
    <li class="col-md-3" data-lang-key="3" data-link-target="/redirect/333">
      <div><a class="watchEpisode" href="/redirect/333"><h4>Vidmoly Duplicate</h4></a></div>
    </li>
  </ul>
</body>
</html>
"""

SAMPLE_MODERN_EPISODE_HTML = """
<!DOCTYPE html>
<html>
<body>
  <section class="watch-group">
    <span class="lang-chip lang-chip--dub">
      <svg title="Deutsch"><use href="#icon-flag-german"></use></svg>
      <span class="lang-chip__txt">DUB</span>
    </span>
    <a class="provider-btn" href="/redirect/m-vidoza" data-provider="Vidoza">
      <img src="/storage/providers/vidoza.svg" alt="Vidoza">
    </a>
    <a class="provider-btn" href="/redirect/m-voe">
      <img src="/storage/providers/voe.svg" alt="VOE">
    </a>
  </section>
  <section class="watch-group">
    <span class="lang-chip lang-chip--sub">
      <svg title="Deutsch"><use href="#icon-flag-german"></use></svg>
      <span class="lang-chip__txt">SUB</span>
    </span>
    <a class="provider-btn" href="/redirect/m-filemoon" data-hoster="Filemoon">Filemoon</a>
  </section>
</body>
</html>
"""

SAMPLE_IFRAME_EPISODE_HTML = """
<!DOCTYPE html>
<html>
<body>
  <iframe src="https://challenges.cloudflare.com/turnstile"></iframe>
  <iframe src="https://player.example.com/embed/ep1"></iframe>
</body>
</html>
"""


class ConfigAndPathTests(unittest.TestCase):
    def test_sanitize_and_output_path(self) -> None:
        self.assertEqual(sanitize_filename('A:B?C*D/E  F... '), "A_B_C_D_E F")
        cfg = AppConfig(download_dir=Path("/dl"), organize_folders=True)
        path = build_episode_output_path(
            {
                "anime": "Attack on Titan: Final?",
                "seasonKey": "1",
                "episode": 2,
                "title_de": "That Day",
            },
            cfg,
        )
        self.assertEqual(
            path,
            Path("/dl") / "Attack on Titan_ Final_" / "Season 1" / "Attack on Titan_ Final_ - S01E02 - That Day.mkv",
        )

        film_path = build_episode_output_path(
            {
                "slug": "my-movie",
                "seasonKey": "filme",
                "episode": 1,
            },
            cfg,
        )
        self.assertEqual(
            film_path,
            Path("/dl") / "my-movie" / "Movies" / "my-movie - Movie_01.mkv",
        )

        flat_cfg = AppConfig(download_dir=Path("/dl"), organize_folders=False)
        flat_path = build_episode_output_path(
            {"anime": "Demo", "seasonKey": "2", "episode": 5},
            flat_cfg,
        )
        self.assertEqual(flat_path, Path("/dl") / "Demo - S02E05.mkv")

    def test_ui_settings_roundtrip_and_relative_download_dir(self) -> None:
        cfg = AppConfig(
            download_dir=Path("/custom/dl"),
            host="0.0.0.0",
            port=6060,
            base_url="https://mirror.example",
            open_browser=False,
            browser_path="C:/chrome.exe",
            request_timeout=(5, 10),
        )
        ui_dict = cfg.to_ui_settings()
        self.assertEqual(set(ui_dict.keys()), set(DEFAULT_SETTINGS.keys()))
        self.assertEqual(ui_dict["download_dir"], str(Path("/custom/dl")))
        self.assertIsInstance(ui_dict["preferred_languages"], list)
        self.assertIsInstance(ui_dict["preferred_hosters"], list)

        updated = cfg.with_ui_settings(
            {
                "download_dir": "relative_out",
                "organize_folders": False,
                "preferred_languages": ["GER-SUB", "eng-dub"],
                "merge_languages": False,
                "deduplicate_audio_languages": False,
                "preferred_hosters": ["VOE", "filemoon"],
                "downloader_backend": "ffmpeg",
                "concurrent_fragments": 6,
                "merger_backend": "mkvmerge",
                "extractor_timeout": 35,
                "extractor_headless": False,
                "overwrite": False,
                "keep_temp_files": True,
            }
        )
        expected_dir = (SRC_PROJECT_ROOT / "relative_out").resolve()
        self.assertEqual(updated.download_dir, expected_dir)
        self.assertEqual(updated.temp_dir, expected_dir / ".tmp")
        self.assertFalse(updated.organize_folders)
        self.assertEqual(updated.preferred_languages, ("ger-sub", "eng-dub"))
        self.assertFalse(updated.merge_languages)
        self.assertFalse(updated.deduplicate_audio_languages)
        self.assertEqual(updated.preferred_hosters, ("voe", "filemoon"))
        self.assertEqual(updated.downloader_backend, "ffmpeg")
        self.assertEqual(updated.concurrent_fragments, 6)
        self.assertEqual(updated.merger_backend, "mkvmerge")
        self.assertEqual(updated.extractor_timeout, 35.0)
        self.assertFalse(updated.extractor_headless)
        self.assertFalse(updated.overwrite)
        self.assertTrue(updated.keep_temp_files)
        # Non-UI fields preserved
        self.assertEqual(updated.host, "0.0.0.0")
        self.assertEqual(updated.port, 6060)
        self.assertEqual(updated.base_url, "https://mirror.example")
        self.assertFalse(updated.open_browser)
        self.assertEqual(updated.browser_path, "C:/chrome.exe")
        self.assertEqual(updated.request_timeout, (5, 10))


class ResolverTests(unittest.TestCase):
    def test_parse_legacy_episode_hosters_sorted_and_deduped(self) -> None:
        cfg = AppConfig()
        grouped = parse_episode_hosters_html(
            SAMPLE_LEGACY_EPISODE_HTML,
            "https://aniworld.to/anime/stream/demo/staffel-1/episode-1",
            cfg.preferred_hosters,
        )
        self.assertEqual(set(grouped.keys()), {"ger-dub", "ger-sub"})
        self.assertEqual(
            [(c.hoster, c.url) for c in grouped["ger-dub"]],
            [
                ("VOE", "https://aniworld.to/redirect/222"),
                ("Vidoza", "https://aniworld.to/redirect/111"),
            ],
        )
        self.assertEqual(len(grouped["ger-sub"]), 1)
        self.assertEqual(grouped["ger-sub"][0].hoster, "Vidmoly")

    def test_parse_modern_episode_hosters(self) -> None:
        cfg = AppConfig()
        grouped = parse_episode_hosters_html(
            SAMPLE_MODERN_EPISODE_HTML,
            "https://aniworld.to/anime/demo/staffel-1/episode-1",
            cfg.preferred_hosters,
        )
        self.assertEqual(set(grouped.keys()), {"ger-dub", "ger-sub"})
        self.assertEqual(
            [(c.hoster, c.url) for c in grouped["ger-dub"]],
            [
                ("VOE", "https://aniworld.to/redirect/m-voe"),
                ("Vidoza", "https://aniworld.to/redirect/m-vidoza"),
            ],
        )
        self.assertEqual(grouped["ger-sub"][0].hoster, "Filemoon")

    def test_parse_iframe_fallback_filters_captcha(self) -> None:
        grouped = parse_episode_hosters_html(
            SAMPLE_IFRAME_EPISODE_HTML,
            "https://example.com/ep/1",
        )
        self.assertEqual(list(grouped.keys()), ["default"])
        self.assertEqual(len(grouped["default"]), 1)
        self.assertEqual(grouped["default"][0].url, "https://player.example.com/embed/ep1")

    def test_select_target_languages_dedupes_jpn_and_single_mode(self) -> None:
        by_lang = {
            "ger-dub": [HosterCandidate("ger-dub", "VOE", "https://x/1")],
            "ger-sub": [HosterCandidate("ger-sub", "VOE", "https://x/2")],
            "eng-sub": [HosterCandidate("eng-sub", "VOE", "https://x/3")],
        }
        cfg = AppConfig(merge_languages=True, deduplicate_audio_languages=True)
        self.assertEqual(select_target_languages(by_lang, cfg), ["ger-dub", "ger-sub"])

        cfg_no_dedupe = AppConfig(merge_languages=True, deduplicate_audio_languages=False)
        self.assertEqual(select_target_languages(by_lang, cfg_no_dedupe), ["ger-dub", "ger-sub", "eng-sub"])

        cfg_single = AppConfig(merge_languages=False)
        self.assertEqual(select_target_languages(by_lang, cfg_single), ["ger-dub"])

    def test_resolve_episode_sources_blocked_and_direct_fallback(self) -> None:
        cfg = AppConfig()
        blocked_resp = mock.MagicMock(status_code=403, text="<html><title>Just a moment...</title></html>")
        session = mock.MagicMock()
        session.get.return_value = blocked_resp
        with self.assertRaises(AniworldBlockedError):
            resolve_episode_sources("https://aniworld.to/anime/demo/staffel-1/episode-1", cfg, session=session)

        empty_resp = mock.MagicMock(status_code=200, text="<html><body>no players</body></html>")
        session.get.return_value = empty_resp
        sources = resolve_episode_sources("https://aniworld.to/anime/demo/staffel-1/episode-1", cfg, session=session)
        self.assertTrue(sources.used_direct_fallback)
        self.assertEqual(sources.by_language["default"][0].url, "https://aniworld.to/anime/demo/staffel-1/episode-1")


class ExtractorBridgeTests(unittest.TestCase):
    def test_direct_m3u8_short_circuits_browser(self) -> None:
        by_lang = {
            "ger-dub": [HosterCandidate("ger-dub", "direct", "https://cdn.example.com/master.m3u8")]
        }
        with mock.patch("src.extractor_bridge.StreamDetector") as mock_det:
            summary = extract_streams_for_languages(["ger-dub"], by_lang, AppConfig())
        mock_det.assert_not_called()
        self.assertEqual(len(summary.streams), 1)
        self.assertEqual(summary.streams[0].stream_url, "https://cdn.example.com/master.m3u8")

    def test_shared_detector_falls_back_across_hosters(self) -> None:
        by_lang = {
            "ger-dub": [
                HosterCandidate("ger-dub", "VOE", "https://aniworld.to/redirect/1"),
                HosterCandidate("ger-dub", "Vidmoly", "https://aniworld.to/redirect/2"),
            ],
            "ger-sub": [
                HosterCandidate("ger-sub", "Filemoon", "https://aniworld.to/redirect/3"),
            ],
        }
        created_instances = []

        class FakeDetector:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.calls = []
                created_instances.append(self)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return None

            async def detect(self, url):
                self.calls.append(url)
                if url.endswith("/1"):
                    return types.SimpleNamespace(stream=None, streams=[], error="timeout")
                if url.endswith("/2"):
                    return types.SimpleNamespace(
                        stream="https://cdn.example.com/dub.m3u8",
                        streams=["https://cdn.example.com/dub.m3u8"],
                        error=None,
                    )
                return types.SimpleNamespace(stream=None, streams=[], error="not found")

        with mock.patch("src.extractor_bridge.StreamDetector", FakeDetector):
            summary = extract_streams_for_languages(["ger-dub", "ger-sub"], by_lang, AppConfig())

        self.assertEqual(len(created_instances), 1)
        self.assertEqual(
            created_instances[0].calls,
            [
                "https://aniworld.to/redirect/1",
                "https://aniworld.to/redirect/2",
                "https://aniworld.to/redirect/3",
            ],
        )
        self.assertEqual(len(summary.streams), 1)
        self.assertEqual(summary.streams[0].hoster, "Vidmoly")
        self.assertEqual(summary.streams[0].stream_url, "https://cdn.example.com/dub.m3u8")
        self.assertEqual(len(summary.errors), 2)


class DownloaderTests(unittest.TestCase):
    def test_yt_dlp_python_api_and_remux_tag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_file = tmp_path / "raw_video.mp4"
            raw_file.write_bytes(b"fake")
            out_file = tmp_path / "tagged.mkv"
            captured = {}

            class FakeYDL:
                def __init__(self, opts):
                    captured["opts"] = opts

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def extract_info(self, url, download=False):
                    captured["url"] = url
                    captured["download"] = download
                    return {"requested_downloads": [{"filepath": str(raw_file)}]}

            status = DownloaderStatus(
                available_backend="yt-dlp (Python-API)",
                yt_dlp_python=True,
                yt_dlp_cli=None,
                ffmpeg_path=Path("C:/bin/ffmpeg.exe"),
            )
            fake_yt_dlp = types.SimpleNamespace(YoutubeDL=FakeYDL)
            with (
                mock.patch("src.downloader.detect_downloader_status", return_value=status),
                mock.patch.dict(sys.modules, {"yt_dlp": fake_yt_dlp}),
                mock.patch("src.downloader._remux_and_tag_mkv", return_value=out_file) as mock_tag,
            ):
                got = download_stream(
                    "https://cdn.example.com/master.m3u8",
                    out_file,
                    referer="https://aniworld.to/redirect/222",
                    audio_language="deu",
                    audio_title="Deutsch (GerDub)",
                    config=AppConfig(downloader_backend="auto"),
                )

            self.assertEqual(got, out_file)
            self.assertEqual(captured["url"], "https://cdn.example.com/master.m3u8")
            self.assertTrue(captured["download"])
            self.assertEqual(captured["opts"]["http_headers"]["Referer"], "https://aniworld.to/redirect/222")
            mock_tag.assert_called_once()
            self.assertFalse(raw_file.exists())

    def test_yt_dlp_cli_uses_no_simulate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_file = tmp_path / "cli.mkv"
            raw_file.write_bytes(b"fake")
            out_file = tmp_path / "final.mkv"

            status = DownloaderStatus(
                available_backend="yt-dlp (CLI)",
                yt_dlp_python=False,
                yt_dlp_cli=Path("C:/bin/yt-dlp.exe"),
                ffmpeg_path=None,
            )

            class FakeProc:
                def __init__(self, lines):
                    import io

                    self.stdout = io.StringIO("\n".join(lines) + "\n")

                def wait(self):
                    return 0

                def kill(self):
                    pass

            lines = [
                "MA_PROGRESS| 42.5%| 3.2MiB/s|00:12|4|10",
                "MA_PROGRESS|100.0%| 4.0MiB/s|00:00|10|10",
                f"MA_FILEPATH:{raw_file}",
            ]
            events: list[tuple[float, str]] = []
            with (
                mock.patch("src.downloader.detect_downloader_status", return_value=status),
                mock.patch("subprocess.Popen", return_value=FakeProc(lines)) as mock_popen,
            ):
                got = download_stream(
                    "https://cdn.example.com/100%.m3u8",
                    out_file,
                    referer="https://aniworld.to/redirect/1",
                    config=AppConfig(downloader_backend="yt-dlp"),
                    progress_callback=lambda pct, detail: events.append((pct, detail)),
                )
            self.assertEqual(got, out_file)
            cmd = mock_popen.call_args[0][0]
            self.assertIn("--no-simulate", cmd)
            self.assertIn("--newline", cmd)
            self.assertIn("--progress-template", cmd)
            self.assertIn("--print", cmd)
            self.assertTrue(any("MA_FILEPATH:" in arg for arg in cmd))
            self.assertIn("--referer", cmd)
            self.assertTrue(any(abs(p - 42.5) < 0.01 and "Frag. 4/10" in d and "3.2MiB/s" in d and "ETA 00:12" in d for p, d in events), events)
            self.assertEqual(events[-1][0], 100.0)

    def test_yt_dlp_python_progress_hook_bytes_and_hls_fragments(self) -> None:
        pct_b, detail_b = extract_yt_dlp_progress(
            {
                "status": "downloading",
                "downloaded_bytes": 512 * 1024,
                "total_bytes": 1024 * 1024,
                "speed": 2 * 1024 * 1024,
                "eta": 65,
            }
        )
        self.assertAlmostEqual(pct_b, 50.0)
        self.assertIn("50.0 %", detail_b)
        self.assertIn("2.0 MiB/s", detail_b)
        self.assertIn("ETA 01:05", detail_b)

        pct_f, detail_f = extract_yt_dlp_progress(
            {
                "status": "downloading",
                "fragment_index": 3,
                "fragment_count": 12,
                "_speed_str": "\x1b[0;32m 1.5MiB/s\x1b[0m",
                "_eta_str": "\x1b[0;33m00:20\x1b[0m",
            }
        )
        self.assertAlmostEqual(pct_f, 25.0)
        self.assertIn("Frag. 3/12", detail_f)
        self.assertIn("1.5MiB/s", detail_f)
        self.assertIn("ETA 00:20", detail_f)
        self.assertNotIn("\x1b", detail_f)

        pct_a, detail_a = extract_yt_dlp_progress(
            {
                "status": "downloading",
                "_percent_str": "\x1b[0;94m 67.3%\x1b[0m",
                "_speed_str": "N/A",
                "_eta_str": "Unknown",
            }
        )
        self.assertAlmostEqual(pct_a, 67.3)
        self.assertEqual(detail_a, "67.3 %")

        # Forward progress_hooks through YoutubeDL and scale 0..95 when FFmpeg tagging runs
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_file = tmp_path / "hook.mp4"
            raw_file.write_bytes(b"fake")
            out_file = tmp_path / "tagged.mkv"
            events: list[tuple[float, str]] = []

            class FakeYDL:
                def __init__(self, opts):
                    self.hooks = opts.get("progress_hooks", [])

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def extract_info(self, url, download=False):
                    for hook in self.hooks:
                        hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "speed": 1024, "eta": 10})
                        hook({"status": "finished"})
                    return {"requested_downloads": [{"filepath": str(raw_file)}]}

            status = DownloaderStatus(
                available_backend="yt-dlp (Python-API)",
                yt_dlp_python=True,
                yt_dlp_cli=None,
                ffmpeg_path=Path("C:/bin/ffmpeg.exe"),
            )
            fake_yt_dlp = types.SimpleNamespace(YoutubeDL=FakeYDL)
            with (
                mock.patch("src.downloader.detect_downloader_status", return_value=status),
                mock.patch.dict(sys.modules, {"yt_dlp": fake_yt_dlp}),
                mock.patch("src.downloader._remux_and_tag_mkv", return_value=out_file),
            ):
                download_stream(
                    "https://cdn.example.com/master.m3u8",
                    out_file,
                    config=AppConfig(downloader_backend="auto"),
                    progress_callback=lambda pct, detail: events.append((pct, detail)),
                )

            self.assertTrue(any(abs(p - 47.5) < 0.01 for p, _ in events), events)
            self.assertTrue(any(abs(p - 95.0) < 0.01 for p, _ in events), events)
            self.assertTrue(any(p == 96.0 and "Remux" in d for p, d in events), events)
            self.assertEqual(events[-1], (100.0, "Done"))

    def test_auto_falls_back_to_ffmpeg_and_errors_when_none_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "out.mkv"
            ffmpeg_only = DownloaderStatus(
                available_backend="ffmpeg (Fallback)",
                yt_dlp_python=False,
                yt_dlp_cli=None,
                ffmpeg_path=Path("C:/bin/ffmpeg.exe"),
            )
            with (
                mock.patch("src.downloader.detect_downloader_status", return_value=ffmpeg_only),
                mock.patch("src.downloader._download_with_ffmpeg", return_value=out_file) as mock_ff,
            ):
                got = download_stream("https://cdn.example.com/video.m3u8", out_file)
            self.assertEqual(got, out_file)
            mock_ff.assert_called_once()

            none_status = DownloaderStatus(
                available_backend=None,
                yt_dlp_python=False,
                yt_dlp_cli=None,
                ffmpeg_path=None,
            )
            with mock.patch("src.downloader.detect_downloader_status", return_value=none_status):
                with self.assertRaises(AppError):
                    download_stream("https://cdn.example.com/video.m3u8", out_file)


@unittest.skipUnless(
    find_tool("ffmpeg") is not None and find_tool("ffprobe") is not None,
    "FFmpeg and FFprobe are required for real end-to-end integration tests",
)
class RealEndToEndIntegrationTests(unittest.TestCase):
    def _create_synthetic_mkv(self, path: Path, size: str, freq: int) -> None:
        ffmpeg = find_tool("ffmpeg")
        assert ffmpeg is not None
        cmd = [
            str(ffmpeg),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=duration=1:size={size}:rate=24",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration=1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ]
        subprocess.run(cmd, check=True)

    def _probe_json(self, path: Path) -> dict:
        ffprobe = find_tool("ffprobe")
        assert ffprobe is not None
        proc = subprocess.run(
            [
                str(ffprobe),
                "-v",
                "error",
                "-show_streams",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(proc.stdout)

    def test_pipeline_merges_two_languages_and_wires_into_ui_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dub_src = root / "src_dub_720p.mkv"
            sub_src = root / "src_sub_1080p.mkv"
            self._create_synthetic_mkv(dub_src, "1280x720", 440)
            self._create_synthetic_mkv(sub_src, "1920x1080", 880)

            download_dir = root / "downloads"
            config = AppConfig(
                download_dir=download_dir,
                temp_dir=download_dir / ".tmp",
                downloader_backend="ffmpeg",
                merger_backend="ffmpeg",
                preferred_languages=("ger-dub", "ger-sub"),
                merge_languages=True,
                keep_temp_files=False,
            )
            pipeline = EpisodePipeline(config)

            fake_sources = EpisodeSources(
                episode_url="https://aniworld.to/anime/demo/staffel-1/episode-1",
                by_language={
                    "ger-dub": [HosterCandidate("ger-dub", "VOE", "https://aniworld.to/redirect/1")],
                    "ger-sub": [HosterCandidate("ger-sub", "Vidmoly", "https://aniworld.to/redirect/2")],
                },
            )
            fake_extraction = ExtractionSummary(
                streams=[
                    ExtractedStream(
                        lang_code="ger-dub",
                        hoster="VOE",
                        page_url="https://aniworld.to/redirect/1",
                        stream_url=str(dub_src),
                        all_streams=(str(dub_src),),
                    ),
                    ExtractedStream(
                        lang_code="ger-sub",
                        hoster="Vidmoly",
                        page_url="https://aniworld.to/redirect/2",
                        stream_url=str(sub_src),
                        all_streams=(str(sub_src),),
                    ),
                ],
                errors=[],
            )

            item = {
                "url": "https://aniworld.to/anime/demo/staffel-1/episode-1",
                "slug": "demo",
                "anime": "Demo Show",
                "seasonKey": "1",
                "seasonLabel": "Staffel 1",
                "episode": 1,
                "title_de": "Auftakt",
                "languages": ["ger-dub", "ger-sub"],
            }

            app = create_ui_app(pipeline=pipeline)
            client = app.test_client()

            with (
                mock.patch("src.pipeline.resolve_episode_sources", return_value=fake_sources),
                mock.patch("src.pipeline.extract_streams_for_languages", return_value=fake_extraction),
            ):
                add_resp = client.post("/api/queue/items", json={"items": [item]})
                self.assertEqual(add_resp.status_code, 200)
                start_resp = client.post("/api/queue/start")
                self.assertEqual(start_resp.status_code, 200)

                deadline = time.monotonic() + 30.0
                snapshot = None
                while time.monotonic() < deadline:
                    snapshot = client.get("/api/queue").get_json()
                    if not snapshot["running"] and snapshot["processed"] == 1:
                        break
                    time.sleep(0.1)

            self.assertIsNotNone(snapshot)
            self.assertEqual(snapshot["done"], 1, snapshot)
            self.assertEqual(snapshot["error"], 0, snapshot)
            self.assertIn("merged with ffmpeg", snapshot["items"][0]["message"])

            expected_out = download_dir / "Demo Show" / "Season 1" / "Demo Show - S01E01 - Auftakt.mkv"
            self.assertTrue(expected_out.is_file(), f"Missing output file: {expected_out}")

            # Temp dir should be cleaned up
            remaining_tmp = list((download_dir / ".tmp").glob("ep_*"))
            self.assertEqual(remaining_tmp, [])

            probe = self._probe_json(expected_out)
            video_streams = [s for s in probe["streams"] if s["codec_type"] == "video"]
            audio_streams = [s for s in probe["streams"] if s["codec_type"] == "audio"]
            self.assertEqual(len(video_streams), 1)
            self.assertEqual(video_streams[0]["width"], 1920)
            self.assertEqual(video_streams[0]["height"], 1080)
            self.assertEqual(len(audio_streams), 2)
            audio_langs = [s.get("tags", {}).get("language") for s in audio_streams]
            self.assertEqual(audio_langs, ["deu", "jpn"])
            self.assertEqual(audio_streams[0]["disposition"]["default"], 1)


class UiSettingsAndStatusIntegrationTests(unittest.TestCase):
    def test_settings_status_and_reset_wired_to_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_dir = root / "init_dl"
            new_dir = root / "new_dl"
            cfg = AppConfig(
                download_dir=init_dir,
                temp_dir=init_dir / ".tmp",
                preferred_languages=("ger-dub", "ger-sub"),
                downloader_backend="auto",
                merger_backend="auto",
            )
            pipeline = EpisodePipeline(cfg)
            app = create_ui_app(pipeline=pipeline)
            client = app.test_client()

            get_res = client.get("/api/settings")
            self.assertEqual(get_res.status_code, 200)
            body = get_res.get_json()
            self.assertEqual(body["settings"]["download_dir"], str(init_dir))
            self.assertEqual(body["settings"]["preferred_languages"], ["ger-dub", "ger-sub"])
            status = body["status"]
            for key in ("browser", "downloader", "yt_dlp", "merger", "mkvmerge", "ffmpeg"):
                self.assertIn(key, status)

            upd_res = client.post(
                "/api/settings",
                json={
                    "download_dir": str(new_dir),
                    "organize_folders": False,
                    "merge_languages": False,
                    "preferred_languages": ["ger-sub"],
                    "merger_backend": "mkvmerge",
                },
            )
            self.assertEqual(upd_res.status_code, 200)
            upd_body = upd_res.get_json()
            self.assertTrue(upd_body["ok"])
            self.assertEqual(pipeline.config.download_dir, new_dir)
            self.assertEqual(pipeline.config.temp_dir, new_dir / ".tmp")
            self.assertFalse(pipeline.config.organize_folders)
            self.assertFalse(pipeline.config.merge_languages)
            self.assertEqual(pipeline.config.preferred_languages, ("ger-sub",))
            self.assertEqual(pipeline.config.merger_backend, "mkvmerge")
            if not upd_body["status"]["mkvmerge"]["available"]:
                self.assertFalse(upd_body["status"]["merger"]["available"])

            reset_res = client.post("/api/settings/reset")
            self.assertEqual(reset_res.status_code, 200)
            self.assertEqual(pipeline.config.download_dir, init_dir)
            self.assertTrue(pipeline.config.organize_folders)
            self.assertTrue(pipeline.config.merge_languages)
            self.assertEqual(pipeline.config.preferred_languages, ("ger-dub", "ger-sub"))
            self.assertEqual(pipeline.config.merger_backend, "auto")

    @unittest.skipUnless(
        find_tool("ffmpeg") is not None and find_tool("ffprobe") is not None,
        "FFmpeg and FFprobe are required for real end-to-end integration tests",
    )
    def test_ui_settings_change_applies_to_queued_episode_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dub_src = root / "src_dub.mkv"
            sub_src = root / "src_sub.mkv"
            helper = RealEndToEndIntegrationTests()
            helper._create_synthetic_mkv(dub_src, "1280x720", 440)
            helper._create_synthetic_mkv(sub_src, "1280x720", 880)

            initial_dir = root / "initial"
            override_dir = root / "override"
            cfg = AppConfig(
                download_dir=initial_dir,
                temp_dir=initial_dir / ".tmp",
                downloader_backend="ffmpeg",
                merger_backend="ffmpeg",
                preferred_languages=("ger-dub", "ger-sub"),
                merge_languages=True,
                organize_folders=True,
            )
            pipeline = EpisodePipeline(cfg)
            client = create_ui_app(pipeline=pipeline).test_client()

            resp = client.post(
                "/api/settings",
                json={
                    "download_dir": str(override_dir),
                    "organize_folders": False,
                    "merge_languages": False,
                    "preferred_languages": ["ger-sub"],
                },
            )
            self.assertEqual(resp.status_code, 200)

            fake_sources = EpisodeSources(
                episode_url="https://aniworld.to/anime/demo/staffel-1/episode-1",
                by_language={
                    "ger-dub": [HosterCandidate("ger-dub", "VOE", "https://aniworld.to/redirect/1")],
                    "ger-sub": [HosterCandidate("ger-sub", "Vidmoly", "https://aniworld.to/redirect/2")],
                },
            )

            def fake_extract(target_langs, _by_lang, _cfg, **_kwargs):
                mapping = {
                    "ger-dub": ExtractedStream("ger-dub", "VOE", "https://aniworld.to/redirect/1", str(dub_src), (str(dub_src),)),
                    "ger-sub": ExtractedStream("ger-sub", "Vidmoly", "https://aniworld.to/redirect/2", str(sub_src), (str(sub_src),)),
                }
                return ExtractionSummary(streams=[mapping[l] for l in target_langs], errors=[])

            item = {
                "url": "https://aniworld.to/anime/demo/staffel-1/episode-1",
                "slug": "demo",
                "anime": "Demo Show",
                "seasonKey": "1",
                "seasonLabel": "Staffel 1",
                "episode": 1,
                "title_de": "Einzeln",
                "languages": ["ger-dub", "ger-sub"],
            }

            with (
                mock.patch("src.pipeline.resolve_episode_sources", return_value=fake_sources),
                mock.patch("src.pipeline.extract_streams_for_languages", side_effect=fake_extract),
            ):
                client.post("/api/queue/items", json={"items": [item]})
                client.post("/api/queue/start")

                deadline = time.monotonic() + 30.0
                snapshot = None
                while time.monotonic() < deadline:
                    snapshot = client.get("/api/queue").get_json()
                    if not snapshot["running"] and snapshot["processed"] == 1:
                        break
                    time.sleep(0.1)

            self.assertIsNotNone(snapshot)
            self.assertEqual(snapshot["done"], 1, snapshot)
            self.assertEqual(snapshot["error"], 0, snapshot)
            self.assertNotIn("merged", snapshot["items"][0]["message"])

            expected_flat = override_dir / "Demo Show - S01E01 - Einzeln.mkv"
            self.assertTrue(expected_flat.is_file(), f"Missing output file: {expected_flat}")

            probe = helper._probe_json(expected_flat)
            audio_streams = [s for s in probe["streams"] if s["codec_type"] == "audio"]
            self.assertEqual(len(audio_streams), 1)
            self.assertEqual(audio_streams[0].get("tags", {}).get("language"), "jpn")

    @unittest.skipUnless(
        find_tool("ffmpeg") is not None and find_tool("ffprobe") is not None,
        "FFmpeg and FFprobe are required for real end-to-end integration tests",
    )
    def test_pipeline_reports_live_progress_stages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dub_src = root / "src_dub.mkv"
            sub_src = root / "src_sub.mkv"
            helper = RealEndToEndIntegrationTests()
            helper._create_synthetic_mkv(dub_src, "1280x720", 440)
            helper._create_synthetic_mkv(sub_src, "1280x720", 880)

            cfg = AppConfig(
                download_dir=root / "dl",
                temp_dir=root / "dl" / ".tmp",
                downloader_backend="ffmpeg",
                merger_backend="ffmpeg",
                preferred_languages=("ger-dub", "ger-sub"),
                merge_languages=True,
            )
            pipeline = EpisodePipeline(cfg)
            reports: list[tuple[float | None, str | None, str | None]] = []

            fake_sources = EpisodeSources(
                episode_url="https://aniworld.to/anime/demo/staffel-1/episode-1",
                by_language={
                    "ger-dub": [HosterCandidate("ger-dub", "VOE", "https://aniworld.to/redirect/1")],
                    "ger-sub": [HosterCandidate("ger-sub", "Vidmoly", "https://aniworld.to/redirect/2")],
                },
            )

            def fake_extract(target_langs, by_lang, _cfg, lang="en", progress_callback=None):
                if progress_callback:
                    progress_callback(0, 2, "Checking ger-dub (VOE)...")
                    progress_callback(1, 2, "Stream found: ger-dub (VOE)")
                    progress_callback(2, 2, "Stream found: ger-sub (Vidmoly)")
                return ExtractionSummary(
                    streams=[
                        ExtractedStream("ger-dub", "VOE", "https://aniworld.to/redirect/1", str(dub_src), (str(dub_src),)),
                        ExtractedStream("ger-sub", "Vidmoly", "https://aniworld.to/redirect/2", str(sub_src), (str(sub_src),)),
                    ],
                    errors=[],
                )

            item = {
                "url": "https://aniworld.to/anime/demo/staffel-1/episode-1",
                "slug": "demo",
                "anime": "Demo Show",
                "seasonKey": "1",
                "seasonLabel": "Staffel 1",
                "episode": 1,
                "title_de": "Progress",
                "languages": ["ger-dub", "ger-sub"],
                "settings": cfg.to_ui_settings(),
                "report_progress": lambda p=None, m=None, *, stage=None: reports.append((p, m, stage)),
            }

            with (
                mock.patch("src.pipeline.resolve_episode_sources", return_value=fake_sources),
                mock.patch("src.pipeline.extract_streams_for_languages", side_effect=fake_extract),
            ):
                res = pipeline.process_episode(item["url"], item)

            self.assertTrue(res["ok"], res)
            stages = {st for _, _, st in reports if st}
            self.assertTrue({"Resolving", "Extracting", "Downloading", "Merging"}.issubset(stages), stages)
            pcts = [float(p) for p, _, _ in reports if p is not None]
            self.assertTrue(pcts, "Expected numeric progress updates")
            self.assertEqual(pcts, sorted(pcts), f"Progress went backwards: {pcts}")
            self.assertGreaterEqual(pcts[-1], 99.0)


@unittest.skipUnless(
    find_tool("ffmpeg") is not None and find_tool("ffprobe") is not None,
    "FFmpeg and FFprobe are required for real manual merge endpoint tests",
)
class ManualMergeEndpointTests(unittest.TestCase):
    def _create_audio_only_m4a(self, path: Path, freq: int) -> None:
        ffmpeg = find_tool("ffmpeg")
        assert ffmpeg is not None
        subprocess.run(
            [
                str(ffmpeg),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={freq}:duration=1",
                "-c:a",
                "aac",
                str(path),
            ],
            check=True,
        )

    def test_manual_merge_two_videos_and_delete_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper = RealEndToEndIntegrationTests()
            file_de = root / "ep_de.mkv"
            file_jp = root / "ep_jp.mkv"
            out_mkv = root / "merged.mkv"
            helper._create_synthetic_mkv(file_de, "1280x720", 440)
            helper._create_synthetic_mkv(file_jp, "1920x1080", 880)

            cfg = AppConfig(download_dir=root, temp_dir=root / ".tmp", merger_backend="ffmpeg")
            client = create_ui_app(cfg).test_client()

            res = client.post(
                "/api/merge",
                json={
                    "output_path": str(out_mkv),
                    "inputs": [
                        {"path": str(file_jp), "language": "jpn", "title": "Japanisch", "default": False},
                        {"path": str(file_de), "language": "ger", "title": "Deutsch", "default": True},
                    ],
                    "backend": "ffmpeg",
                    "overwrite": True,
                    "delete_sources": True,
                },
            )
            self.assertEqual(res.status_code, 200, res.get_json())
            body = res.get_json()
            self.assertTrue(body["ok"])
            self.assertEqual(body["backend"], "ffmpeg")
            self.assertTrue(out_mkv.is_file())
            self.assertFalse(file_de.exists())
            self.assertFalse(file_jp.exists())

            probe = helper._probe_json(out_mkv)
            video_streams = [s for s in probe["streams"] if s["codec_type"] == "video"]
            audio_streams = [s for s in probe["streams"] if s["codec_type"] == "audio"]
            self.assertEqual(len(video_streams), 1)
            self.assertEqual(video_streams[0]["width"], 1920)
            self.assertEqual([s.get("tags", {}).get("language") for s in audio_streams], ["deu", "jpn"])
            self.assertEqual(audio_streams[0]["disposition"]["default"], 1)

    def test_manual_merge_mixed_video_and_audio_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper = RealEndToEndIntegrationTests()
            video_src = root / "video.mkv"
            audio_src = root / "extra_de.m4a"
            out_mkv = root / "mixed.mkv"
            helper._create_synthetic_mkv(video_src, "1280x720", 440)
            self._create_audio_only_m4a(audio_src, 660)

            cfg = AppConfig(download_dir=root, temp_dir=root / ".tmp", merger_backend="ffmpeg")
            client = create_ui_app(cfg).test_client()

            res = client.post(
                "/api/merge",
                json={
                    "output_path": str(out_mkv),
                    "inputs": [
                        {"path": str(video_src), "language": "jpn", "title": "Original", "default": False},
                        {"path": str(audio_src), "language": "ger", "title": "Deutsch", "default": True},
                    ],
                    "backend": "ffmpeg",
                    "overwrite": True,
                },
            )
            self.assertEqual(res.status_code, 200, res.get_json())
            self.assertTrue(out_mkv.is_file())

            probe = helper._probe_json(out_mkv)
            video_streams = [s for s in probe["streams"] if s["codec_type"] == "video"]
            audio_streams = [s for s in probe["streams"] if s["codec_type"] == "audio"]
            self.assertEqual(len(video_streams), 1)
            self.assertEqual(len(audio_streams), 2)
            langs = [s.get("tags", {}).get("language") for s in audio_streams]
            self.assertEqual(langs, ["deu", "jpn"])
            self.assertEqual(audio_streams[0]["disposition"]["default"], 1)

    def test_manual_merge_validation_missing_input_and_no_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / "exists.mkv"
            existing.write_bytes(b"already-here")
            cfg = AppConfig(download_dir=root, temp_dir=root / ".tmp", merger_backend="ffmpeg")
            client = create_ui_app(cfg).test_client()

            r_missing = client.post(
                "/api/merge",
                json={
                    "output_path": str(root / "out.mkv"),
                    "inputs": [{"path": str(root / "missing.mkv"), "language": "ger"}],
                },
            )
            self.assertEqual(r_missing.status_code, 400)
            self.assertEqual(r_missing.get_json()["code"], "invalid_request")

            r_exists = client.post(
                "/api/merge",
                json={
                    "output_path": str(existing),
                    "inputs": [{"path": str(existing), "language": "ger"}],
                    "overwrite": False,
                },
            )
            self.assertEqual(r_exists.status_code, 400)
            self.assertEqual(r_exists.get_json()["code"], "invalid_request")


if __name__ == "__main__":
    unittest.main()
