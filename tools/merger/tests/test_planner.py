"""Tests for merge planning logic."""

from __future__ import annotations

import unittest
from pathlib import Path

from mkv_merger.exceptions import NoMatchingTracksError, ValidationError
from mkv_merger.models import (
    MediaInfo,
    MergeConfig,
    SourceSlot,
    SubtitleKind,
    TrackInfo,
    TrackType,
)
from mkv_merger.planner import build_merge_plan


def _make_media(
    slot: SourceSlot,
    name: str,
    tracks: list[TrackInfo],
    *,
    duration: float = 3600.0,
    has_chapters: bool = False,
    has_attachments: bool = False,
) -> MediaInfo:
    return MediaInfo(
        path=Path(name),
        source_slot=slot,
        duration_seconds=duration,
        file_size_bytes=1_000_000,
        container_bitrate=10_000_000,
        tracks=tracks,
        has_chapters=has_chapters,
        chapter_count=5 if has_chapters else 0,
        has_attachments=has_attachments,
        attachment_count=2 if has_attachments else 0,
        probed_by="test",
    )


class TestPlanner(unittest.TestCase):
    def test_picks_best_video_from_a_and_best_audio_across_both(self) -> None:
        media_a = _make_media(
            SourceSlot.FILE_A,
            "a.mkv",
            [
                TrackInfo(
                    SourceSlot.FILE_A, Path("a.mkv"), 0, 0, TrackType.VIDEO,
                    codec="hevc", width=3840, height=2160, bitrate=18_000_000,
                    bit_depth=10, hdr_format="hdr10",
                ),
                TrackInfo(
                    SourceSlot.FILE_A, Path("a.mkv"), 1, 0, TrackType.AUDIO,
                    codec="truehd", language="eng", channels=8, bitrate=4_000_000,
                ),
                TrackInfo(
                    SourceSlot.FILE_A, Path("a.mkv"), 2, 0, TrackType.SUBTITLE,
                    codec="subrip", language="eng", subtitle_kind=SubtitleKind.FULL,
                ),
            ],
            has_chapters=True,
        )
        media_b = _make_media(
            SourceSlot.FILE_B,
            "b.mkv",
            [
                TrackInfo(
                    SourceSlot.FILE_B, Path("b.mkv"), 0, 0, TrackType.VIDEO,
                    codec="h264", width=1920, height=1080, bitrate=10_000_000,
                ),
                TrackInfo(
                    SourceSlot.FILE_B, Path("b.mkv"), 1, 0, TrackType.AUDIO,
                    codec="dts-hd ma", language="deu", channels=6, bitrate=2_500_000,
                ),
                TrackInfo(
                    SourceSlot.FILE_B, Path("b.mkv"), 2, 1, TrackType.AUDIO,
                    codec="ac3", language="eng", channels=6, bitrate=448_000,
                ),
                TrackInfo(
                    SourceSlot.FILE_B, Path("b.mkv"), 3, 0, TrackType.SUBTITLE,
                    codec="ass", language="deu", forced=True, subtitle_kind=SubtitleKind.FORCED,
                ),
                TrackInfo(
                    SourceSlot.FILE_B, Path("b.mkv"), 4, 1, TrackType.SUBTITLE,
                    codec="subrip", language="deu", subtitle_kind=SubtitleKind.FULL,
                ),
            ],
            has_attachments=True,
        )

        config = MergeConfig(audio_languages=("de", "en"))
        plan = build_merge_plan(media_a, media_b, config, backend="mkvmerge")

        self.assertEqual(plan.video_track.track.source_slot, SourceSlot.FILE_A)
        self.assertTrue(plan.video_track.set_default)

        # Priority order: deu (from B), then eng (TrueHD from A beats AC3 from B)
        self.assertEqual(len(plan.audio_tracks), 2)
        self.assertEqual(plan.audio_tracks[0].track.language, "deu")
        self.assertEqual(plan.audio_tracks[0].track.source_slot, SourceSlot.FILE_B)
        self.assertTrue(plan.audio_tracks[0].set_default)
        self.assertEqual(plan.audio_tracks[1].track.language, "eng")
        self.assertEqual(plan.audio_tracks[1].track.source_slot, SourceSlot.FILE_A)
        self.assertFalse(plan.audio_tracks[1].set_default)

        # Subtitles: deu forced (default+forced), deu full, eng full
        self.assertEqual(len(plan.subtitle_tracks), 3)
        self.assertEqual(plan.subtitle_tracks[0].track.language, "deu")
        self.assertTrue(plan.subtitle_tracks[0].set_forced)
        self.assertTrue(plan.subtitle_tracks[0].set_default)
        self.assertEqual(plan.subtitle_tracks[1].track.language, "deu")
        self.assertFalse(plan.subtitle_tracks[1].set_forced)
        self.assertEqual(plan.subtitle_tracks[2].track.language, "eng")

        # Chapters from A (video source); attachments from B (supplied ASS subtitle)
        self.assertEqual(plan.chapters_source, SourceSlot.FILE_A)
        self.assertEqual(plan.attachment_sources, [SourceSlot.FILE_B])
        self.assertIn("Merge plan", plan.summary())

    def test_sdh_fallback_when_no_full_subtitle(self) -> None:
        media_a = _make_media(
            SourceSlot.FILE_A,
            "a.mkv",
            [
                TrackInfo(SourceSlot.FILE_A, Path("a.mkv"), 0, 0, TrackType.VIDEO, codec="h264", width=1280, height=720),
                TrackInfo(SourceSlot.FILE_A, Path("a.mkv"), 1, 0, TrackType.AUDIO, codec="ac3", language="eng", channels=6),
                TrackInfo(
                    SourceSlot.FILE_A, Path("a.mkv"), 2, 0, TrackType.SUBTITLE,
                    codec="subrip", language="eng", hearing_impaired=True, subtitle_kind=SubtitleKind.SDH,
                ),
            ],
        )
        media_b = _make_media(
            SourceSlot.FILE_B,
            "b.mkv",
            [
                TrackInfo(SourceSlot.FILE_B, Path("b.mkv"), 0, 0, TrackType.VIDEO, codec="h264", width=1280, height=720),
                TrackInfo(SourceSlot.FILE_B, Path("b.mkv"), 1, 0, TrackType.AUDIO, codec="ac3", language="eng", channels=2),
            ],
        )
        plan = build_merge_plan(media_a, media_b, MergeConfig(audio_languages=("en",)), "ffmpeg")
        self.assertEqual(len(plan.subtitle_tracks), 1)
        self.assertEqual(plan.subtitle_tracks[0].track.subtitle_kind, SubtitleKind.SDH)

    def test_no_matching_audio_fallback_and_strict_error(self) -> None:
        media_a = _make_media(
            SourceSlot.FILE_A,
            "a.mkv",
            [
                TrackInfo(SourceSlot.FILE_A, Path("a.mkv"), 0, 0, TrackType.VIDEO, codec="h264", width=1280, height=720),
                TrackInfo(SourceSlot.FILE_A, Path("a.mkv"), 1, 0, TrackType.AUDIO, codec="ac3", language="jpn", channels=2),
            ],
        )
        media_b = _make_media(
            SourceSlot.FILE_B,
            "b.mkv",
            [
                TrackInfo(SourceSlot.FILE_B, Path("b.mkv"), 0, 0, TrackType.VIDEO, codec="h264", width=1280, height=720),
                TrackInfo(SourceSlot.FILE_B, Path("b.mkv"), 1, 0, TrackType.AUDIO, codec="flac", language="fra", channels=2),
            ],
        )

        # Fallback enabled -> picks FLAC fra + warning
        plan = build_merge_plan(
            media_a, media_b, MergeConfig(audio_languages=("de",), fallback_to_best_audio=True), "ffmpeg"
        )
        self.assertEqual(plan.audio_tracks[0].track.language, "fra")
        self.assertTrue(any("fell back" in w for w in plan.warnings))

        # Fallback disabled -> raises NoMatchingTracksError
        with self.assertRaises(NoMatchingTracksError):
            build_merge_plan(
                media_a, media_b, MergeConfig(audio_languages=("de",), fallback_to_best_audio=False), "ffmpeg"
            )

    def test_duration_mismatch_warning_and_error(self) -> None:
        va = [
            TrackInfo(SourceSlot.FILE_A, Path("a.mkv"), 0, 0, TrackType.VIDEO, codec="h264", width=1280, height=720),
            TrackInfo(SourceSlot.FILE_A, Path("a.mkv"), 1, 0, TrackType.AUDIO, codec="ac3", language="deu", channels=2),
        ]
        vb = [
            TrackInfo(SourceSlot.FILE_B, Path("b.mkv"), 0, 0, TrackType.VIDEO, codec="h264", width=1280, height=720),
            TrackInfo(SourceSlot.FILE_B, Path("b.mkv"), 1, 0, TrackType.AUDIO, codec="ac3", language="deu", channels=2),
        ]
        ma = _make_media(SourceSlot.FILE_A, "a.mkv", va, duration=3600.0)
        mb = _make_media(SourceSlot.FILE_B, "b.mkv", vb, duration=3630.0)

        plan = build_merge_plan(ma, mb, MergeConfig(on_duration_mismatch="warn"), "ffmpeg")
        self.assertTrue(any("Duration mismatch" in w for w in plan.warnings))

        with self.assertRaises(ValidationError):
            build_merge_plan(ma, mb, MergeConfig(on_duration_mismatch="error"), "ffmpeg")


if __name__ == "__main__":
    unittest.main()
