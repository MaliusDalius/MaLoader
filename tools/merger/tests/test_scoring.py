"""Tests for explainable video, audio, and subtitle quality scoring."""

from __future__ import annotations

import unittest
from pathlib import Path

from mkv_merger.models import SourceSlot, SubtitleKind, TrackInfo, TrackType
from mkv_merger.scoring import score_audio, score_subtitle, score_video


def _video(
    *,
    width: int = 1920,
    height: int = 1080,
    codec: str = "hevc",
    bitrate: int = 8_000_000,
    bit_depth: int = 8,
    hdr_format: str | None = None,
    fps: float = 23.976,
    attached_pic: bool = False,
) -> TrackInfo:
    return TrackInfo(
        source_slot=SourceSlot.FILE_A,
        source_path=Path("a.mkv"),
        track_id=0,
        type_index=0,
        track_type=TrackType.VIDEO,
        codec=codec,
        width=width,
        height=height,
        bitrate=bitrate,
        bit_depth=bit_depth,
        hdr_format=hdr_format,
        fps=fps,
        attached_pic=attached_pic,
    )


def _audio(
    *,
    codec: str = "ac3",
    channels: int = 6,
    bitrate: int = 448_000,
    sample_rate: int = 48_000,
    commentary: bool = False,
    visual_impaired: bool = False,
) -> TrackInfo:
    return TrackInfo(
        source_slot=SourceSlot.FILE_A,
        source_path=Path("a.mkv"),
        track_id=1,
        type_index=0,
        track_type=TrackType.AUDIO,
        codec=codec,
        language="deu",
        channels=channels,
        bitrate=bitrate,
        sample_rate=sample_rate,
        commentary=commentary,
        visual_impaired=visual_impaired,
    )


def _sub(*, codec: str = "subrip", hearing_impaired: bool = False, commentary: bool = False) -> TrackInfo:
    return TrackInfo(
        source_slot=SourceSlot.FILE_A,
        source_path=Path("a.mkv"),
        track_id=2,
        type_index=0,
        track_type=TrackType.SUBTITLE,
        codec=codec,
        language="deu",
        hearing_impaired=hearing_impaired,
        commentary=commentary,
        subtitle_kind=SubtitleKind.COMMENTARY
        if commentary
        else SubtitleKind.SDH
        if hearing_impaired
        else SubtitleKind.FULL,
    )


class TestScoring(unittest.TestCase):
    def test_video_4k_beats_1080p(self) -> None:
        v4k = _video(width=3840, height=2160, bitrate=15_000_000)
        v1080 = _video(width=1920, height=1080, bitrate=20_000_000)
        self.assertGreater(score_video(v4k).total, score_video(v1080).total)

    def test_video_cropped_1080p_beats_720p(self) -> None:
        v1080_scope = _video(width=1920, height=800, bitrate=6_000_000)
        v720 = _video(width=1280, height=720, bitrate=10_000_000)
        self.assertGreater(score_video(v1080_scope).total, score_video(v720).total)

    def test_video_hevc_beats_h264_at_same_bitrate(self) -> None:
        hevc = _video(codec="hevc", bitrate=8_000_000)
        h264 = _video(codec="h264", bitrate=8_000_000)
        self.assertGreater(score_video(hevc).total, score_video(h264).total)

    def test_video_hdr_and_10bit_bonuses(self) -> None:
        dv = _video(bit_depth=10, hdr_format="dv")
        hdr10 = _video(bit_depth=10, hdr_format="hdr10")
        sdr10 = _video(bit_depth=10, hdr_format=None)
        sdr8 = _video(bit_depth=8, hdr_format=None)
        self.assertGreater(score_video(dv, prefer_hdr=True).total, score_video(hdr10, prefer_hdr=True).total)
        self.assertGreater(score_video(hdr10, prefer_hdr=True).total, score_video(sdr10, prefer_hdr=True).total)
        self.assertGreater(score_video(sdr10).total, score_video(sdr8).total)
        # Without prefer_hdr, HDR10 and SDR10 score equally
        self.assertEqual(
            score_video(hdr10, prefer_hdr=False).total,
            score_video(sdr10, prefer_hdr=False).total,
        )

    def test_video_attached_pic_heavily_penalized(self) -> None:
        cover = _video(width=3000, height=3000, attached_pic=True)
        real = _video(width=640, height=360, bitrate=500_000)
        self.assertGreater(score_video(real).total, score_video(cover).total)

    def test_audio_quality_ranking(self) -> None:
        truehd = _audio(codec="truehd (Atmos)", channels=8, bitrate=4_500_000)
        dtshd = _audio(codec="DTS-HD MA", channels=6, bitrate=3_000_000)
        ac3 = _audio(codec="ac3", channels=6, bitrate=448_000)
        aac = _audio(codec="aac", channels=2, bitrate=192_000)
        commentary = _audio(codec="truehd", channels=8, bitrate=4_500_000, commentary=True)
        self.assertGreater(score_audio(truehd).total, score_audio(dtshd).total)
        self.assertGreater(score_audio(dtshd).total, score_audio(ac3).total)
        self.assertGreater(score_audio(ac3).total, score_audio(aac).total)
        self.assertGreater(score_audio(aac).total, score_audio(commentary).total)

    def test_subtitle_format_ranking(self) -> None:
        ass = _sub(codec="ass")
        srt = _sub(codec="subrip")
        pgs = _sub(codec="hdmv_pgs_subtitle")
        vobsub = _sub(codec="dvd_subtitle")
        sdh = _sub(codec="subrip", hearing_impaired=True)
        self.assertGreater(score_subtitle(ass).total, score_subtitle(srt).total)
        self.assertGreater(score_subtitle(srt).total, score_subtitle(pgs).total)
        self.assertGreater(score_subtitle(pgs).total, score_subtitle(vobsub).total)
        self.assertGreater(score_subtitle(srt).total, score_subtitle(sdh).total)


if __name__ == "__main__":
    unittest.main()
