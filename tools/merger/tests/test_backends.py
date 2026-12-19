"""Tests for mkvmerge/ffmpeg command builders, progress parsers, and tool discovery."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mkv_merger.backends import (
    FfmpegBackend,
    MkvmergeBackend,
    parse_ffmpeg_progress,
    parse_mkvmerge_progress,
)
from mkv_merger.models import (
    MediaInfo,
    MergePlan,
    PlannedTrack,
    SourceSlot,
    SubtitleKind,
    TrackInfo,
    TrackScore,
    TrackType,
)
from mkv_merger.tools import find_tool, parse_mkvmerge_major_version


def _sample_plan(*, include_b: bool = True) -> MergePlan:
    va = TrackInfo(SourceSlot.FILE_A, Path("a.mkv"), 0, 0, TrackType.VIDEO, codec="hevc", width=1920, height=1080)
    aa = TrackInfo(SourceSlot.FILE_A, Path("a.mkv"), 1, 0, TrackType.AUDIO, codec="ac3", language="eng", channels=6)
    ab = TrackInfo(
        SourceSlot.FILE_B, Path("b.mkv"), 1, 0, TrackType.AUDIO,
        codec="flac", language="deu", language_inferred=True, channels=6,
    )
    sb = TrackInfo(
        SourceSlot.FILE_B, Path("b.mkv"), 2, 0, TrackType.SUBTITLE,
        codec="ass", language="deu", forced=True, subtitle_kind=SubtitleKind.FORCED,
    )
    ma = MediaInfo(Path("a.mkv"), SourceSlot.FILE_A, 120.0, 1000, 1000, [va, aa], has_chapters=True, chapter_count=3)
    mb = MediaInfo(Path("b.mkv"), SourceSlot.FILE_B, 120.0, 1000, 1000, [ab, sb], has_attachments=True, attachment_count=1)
    audio_tracks = (
        [
            PlannedTrack(ab, TrackScore(1000), set_default=True),
            PlannedTrack(aa, TrackScore(800), set_default=False),
        ]
        if include_b
        else [PlannedTrack(aa, TrackScore(800), set_default=True)]
    )
    sub_tracks = (
        [PlannedTrack(sb, TrackScore(300), set_default=True, set_forced=True)]
        if include_b
        else []
    )
    return MergePlan(
        backend="mkvmerge",
        media_a=ma,
        media_b=mb,
        video_track=PlannedTrack(va, TrackScore(3500), set_default=True),
        audio_tracks=audio_tracks,
        subtitle_tracks=sub_tracks,
        chapters_source=SourceSlot.FILE_A,
        attachment_sources=[SourceSlot.FILE_B] if include_b else [],
    )


class TestBackends(unittest.TestCase):
    def test_mkvmerge_command_modern_flags_and_order(self) -> None:
        plan = _sample_plan(include_b=True)
        backend = MkvmergeBackend(Path("mkvmerge"), version="mkvmerge v86.0 ('Winter') 64-bit")
        cmd = backend.build_command(plan, Path("out.mkv"))

        self.assertEqual(cmd[0], "mkvmerge")
        self.assertIn("--gui-mode", cmd)
        self.assertNotIn("--ui-language", cmd)

        # Verify per-input options appear strictly before their input file
        idx_a = cmd.index("a.mkv")
        idx_b = cmd.index("b.mkv")
        self.assertLess(cmd.index("--video-tracks"), idx_a)
        self.assertLess(cmd.index("--default-track-flag"), idx_a)
        self.assertLess(cmd.index("--no-video"), idx_b)
        self.assertGreater(cmd.index("--no-video"), idx_a)
        self.assertIn("--forced-display-flag", cmd[idx_a:idx_b])
        self.assertIn("--language", cmd[idx_a:idx_b])
        self.assertIn("1:deu", cmd[idx_a:idx_b])
        self.assertIn("--track-order", cmd)
        order_val = cmd[cmd.index("--track-order") + 1]
        self.assertEqual(order_val, "0:0,1:1,0:1,1:2")

    def test_mkvmerge_legacy_flags_and_omits_unused_input(self) -> None:
        plan = _sample_plan(include_b=False)
        backend = MkvmergeBackend(Path("mkvmerge"), version="mkvmerge v55.0 ('Old') 64-bit")
        cmd = backend.build_command(plan, Path("out.mkv"))

        self.assertIn("--default-track", cmd)
        self.assertNotIn("--default-track-flag", cmd)
        self.assertNotIn("b.mkv", cmd)
        self.assertEqual(cmd[cmd.index("--track-order") + 1], "0:0,0:1")

    def test_ffmpeg_command_mappings_and_dispositions(self) -> None:
        plan = _sample_plan(include_b=True)
        backend = FfmpegBackend(Path("ffmpeg"))
        cmd = backend.build_command(plan, Path("out.mkv"))

        self.assertEqual(cmd[-2:], ["-f", "matroska", "out.mkv"][-2:])
        self.assertIn("default+forced", cmd)
        self.assertIn("language=deu", cmd)
        # Video A:0, Audio B:1 then A:1, Subtitle B:2
        self.assertIn("0:0", cmd)
        self.assertIn("1:1", cmd)
        self.assertIn("0:1", cmd)
        self.assertIn("1:2", cmd)
        self.assertIn("1:t?", cmd)
        self.assertEqual(cmd[cmd.index("-map_chapters") + 1], "0")

    def test_progress_and_version_parsers(self) -> None:
        self.assertEqual(parse_mkvmerge_progress("#GUI#progress 42%"), 42.0)
        self.assertEqual(parse_mkvmerge_progress("Progress: 87%"), 87.0)
        self.assertIsNone(parse_mkvmerge_progress("unrelated line"))

        self.assertAlmostEqual(parse_ffmpeg_progress("out_time_us=50000000", 100.0) or 0.0, 50.0)
        self.assertEqual(parse_ffmpeg_progress("progress=end", 100.0), 100.0)
        self.assertIsNone(parse_ffmpeg_progress("frame=120", 100.0))

        self.assertEqual(parse_mkvmerge_major_version("mkvmerge v86.0 ('Winter') 64-bit"), 86)
        self.assertEqual(parse_mkvmerge_major_version("mkvmerge v55.0.0"), 55)
        self.assertIsNone(parse_mkvmerge_major_version(None))

    def test_find_tool_respects_env_var(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / ("mkvmerge.exe" if os.name == "nt" else "mkvmerge")
            fake_bin.write_text("stub", encoding="utf-8")
            with mock.patch.dict(os.environ, {"MKVMERGE_PATH": str(fake_bin)}):
                found = find_tool("mkvmerge")
                self.assertEqual(found, fake_bin.resolve())


if __name__ == "__main__":
    unittest.main()
