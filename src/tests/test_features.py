"""Tests for packaging/release build, download_all_languages, and ffprobe quality inspection."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import build_release
from src.cli import cmd_probe
from src.config import AppConfig, get_runtime_base_dir
from src.extractor_bridge import ExtractedStream, ExtractionSummary
from src.main import build_parser, config_from_args, create_ui_app
from src.quality_probe import (
    format_quality_report,
    parse_hls_master_variants,
    probe_episode,
    probe_local_file,
    resolution_label_for,
)
from src.resolver import EpisodeSources, HosterCandidate, select_target_languages
from tools.merger.mkv_merger.tools import find_tool
from tools.ui import DEFAULT_SETTINGS


class PackagingAndReleaseTests(unittest.TestCase):
    def test_pyproject_declares_maloader_entrypoint(self) -> None:
        pyproject_path = PROJECT_ROOT / "pyproject.toml"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["name"], "maloader")
        self.assertEqual(data["project"]["scripts"]["maloader"], "src.main:main")

    def test_version_flag_outputs_maloader_version(self) -> None:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            with self.assertRaises(SystemExit) as ctx:
                build_parser().parse_args(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("maloader ", buf.getvalue())

    def test_build_release_dry_run(self) -> None:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = build_release.main(["--dry-run", "--version", "1.2.3"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("maloader-1.2.3-", out)
        self.assertIn("PyInstaller", out)
        self.assertIn("locales", out)
        self.assertIn("tools/ui/static", out)

    def test_runtime_base_dir_handles_frozen(self) -> None:
        self.assertEqual(get_runtime_base_dir(), PROJECT_ROOT)
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertEqual(get_runtime_base_dir(), Path.cwd())


class AllLanguagesTests(unittest.TestCase):
    def test_select_target_languages_all_languages_mode(self) -> None:
        by_lang = {
            "ger-dub": [HosterCandidate("ger-dub", "VOE", "https://x/1")],
            "ger-sub": [HosterCandidate("ger-sub", "VOE", "https://x/2")],
            "eng-sub": [HosterCandidate("eng-sub", "VOE", "https://x/3")],
            "custom-fra": [HosterCandidate("custom-fra", "VOE", "https://x/4")],
        }
        # Even with merge_languages=False, download_all_languages includes all (respecting audio dedupe)
        cfg_dedupe = AppConfig(
            download_all_languages=True,
            merge_languages=False,
            deduplicate_audio_languages=True,
        )
        self.assertEqual(
            select_target_languages(by_lang, cfg_dedupe),
            ["ger-dub", "ger-sub", "custom-fra"],
        )

        # Without deduplication, every single variant including eng-sub is kept
        cfg_no_dedupe = AppConfig(
            download_all_languages=True,
            merge_languages=False,
            deduplicate_audio_languages=False,
        )
        self.assertEqual(
            select_target_languages(by_lang, cfg_no_dedupe),
            ["ger-dub", "ger-sub", "eng-sub", "custom-fra"],
        )

    def test_all_languages_cli_and_settings_roundtrip(self) -> None:
        args = build_parser().parse_args(["--all-languages", "--no-dedupe-audio", "download", "demo"])
        cfg = config_from_args(args)
        self.assertTrue(cfg.download_all_languages)
        self.assertTrue(cfg.merge_languages)
        self.assertFalse(cfg.deduplicate_audio_languages)

        ui_settings = cfg.to_ui_settings()
        self.assertEqual(set(ui_settings.keys()), set(DEFAULT_SETTINGS.keys()))
        self.assertTrue(ui_settings["download_all_languages"])
        self.assertFalse(ui_settings["deduplicate_audio_languages"])


class QualityProbeTests(unittest.TestCase):
    def test_resolution_label_handles_cinemascope(self) -> None:
        self.assertEqual(resolution_label_for(3840, 2160), "2160p")
        self.assertEqual(resolution_label_for(1920, 1080), "1080p")
        self.assertEqual(resolution_label_for(1920, 800), "1080p")
        self.assertEqual(resolution_label_for(1280, 720), "720p")
        self.assertEqual(resolution_label_for(854, 480), "480p")

    def test_parse_hls_master_variants(self) -> None:
        playlist = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=1280x720,FRAME-RATE=23.976,CODECS="avc1.4d401f,mp4a.40.2"
720p.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=4500000,RESOLUTION=1920x1080,FRAME-RATE=23.976,CODECS="avc1.640028,mp4a.40.2"
1080p.m3u8
"""
        tiers = parse_hls_master_variants(playlist)
        self.assertEqual(len(tiers), 2)
        self.assertEqual(tiers[0]["resolution_label"], "1080p")
        self.assertEqual(tiers[0]["bitrate_kbps"], 4500)
        self.assertEqual(tiers[1]["resolution_label"], "720p")

    @unittest.skipUnless(
        find_tool("ffmpeg") is not None and find_tool("ffprobe") is not None,
        "FFmpeg and FFprobe required",
    )
    def test_real_ffprobe_file_episode_cli_and_api(self) -> None:
        ffmpeg = find_tool("ffmpeg")
        assert ffmpeg is not None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v1080 = root / "ep_1080p.mkv"
            v720 = root / "ep_720p.mkv"
            for path, size, freq in ((v1080, "1920x1080", 440), (v720, "1280x720", 880)):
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

            file_report = probe_local_file(v1080)
            self.assertEqual(file_report.source_type, "file")
            self.assertIsNotNone(file_report.best_video)
            self.assertEqual(file_report.best_video.resolution_label, "1080p")
            self.assertEqual(file_report.best_video.codec, "h264")
            self.assertEqual(len(file_report.variants[0].audio), 1)
            self.assertEqual(file_report.variants[0].audio[0].codec, "aac")
            text_out = format_quality_report(file_report)
            self.assertIn("1080p", text_out)
            self.assertIn("AAC", text_out)

            # CLI probe on local file (--json)
            buf = io.StringIO()
            args = build_parser().parse_args(["probe", str(v1080), "--json"])
            rc = cmd_probe(args, AppConfig(), out=buf)
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["best_video"]["resolution_label"], "1080p")

            # Episode probe comparing two variants (1080p vs 720p)
            fake_sources = EpisodeSources(
                episode_url="https://aniworld.to/anime/demo/staffel-1/episode-1",
                by_language={
                    "ger-dub": [HosterCandidate("ger-dub", "VOE", "https://aniworld.to/redirect/1")],
                    "ger-sub": [HosterCandidate("ger-sub", "Vidmoly", "https://aniworld.to/redirect/2")],
                },
            )
            fake_extraction = ExtractionSummary(
                streams=[
                    ExtractedStream("ger-dub", "VOE", "https://aniworld.to/redirect/1", str(v720), (str(v720),)),
                    ExtractedStream("ger-sub", "Vidmoly", "https://aniworld.to/redirect/2", str(v1080), (str(v1080),)),
                ],
                errors=[],
            )
            with (
                mock.patch("src.quality_probe.resolve_episode_sources", return_value=fake_sources),
                mock.patch("src.quality_probe.extract_streams_for_languages", return_value=fake_extraction),
            ):
                ep_report = probe_episode("https://aniworld.to/anime/demo/staffel-1/episode-1", AppConfig())
                self.assertEqual(len(ep_report.variants), 2)
                self.assertEqual(ep_report.best_video.resolution_label, "1080p")

                # Wired POST /api/probe via create_ui_app
                client = create_ui_app(AppConfig(download_dir=root, temp_dir=root / ".tmp")).test_client()
                api_res = client.post(
                    "/api/probe",
                    json={"url": "https://aniworld.to/anime/demo/staffel-1/episode-1", "all_languages": True},
                )
                self.assertEqual(api_res.status_code, 200)
                api_body = api_res.get_json()
                self.assertTrue(api_body["ok"])
                self.assertEqual(api_body["best_video"]["resolution_label"], "1080p")


if __name__ == "__main__":
    unittest.main()
