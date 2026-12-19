"""Explainable quality scoring for video, audio, and subtitle tracks."""

from __future__ import annotations

import math

from .models import TrackInfo, TrackScore


def _codec_key(track: TrackInfo) -> str:
    return f"{track.codec or ''} {track.codec_id or ''}".lower()


def _video_codec_efficiency(track: TrackInfo) -> float:
    """Relative compression efficiency multiplier compared to H.264 (1.0)."""
    text = _codec_key(track)
    if "av1" in text or "v_av1" in text or "av01" in text:
        return 1.50
    if any(k in text for k in ("hevc", "h.265", "h265", "mpeg-h/hevc", "x265")):
        return 1.35
    if "vp9" in text:
        return 1.25
    if any(k in text for k in ("avc", "h.264", "h264", "mpeg-4p10", "x264")):
        return 1.00
    if any(k in text for k in ("vc-1", "vc1", "mpeg-4", "mpeg4", "asp", "vp8")):
        return 0.75
    if "mpeg2" in text or "mpeg-2" in text or "v_mpeg2" in text:
        return 0.60
    return 0.90


def _resolution_tier_score(width: int, height: int) -> tuple[float, float]:
    """Compute (tier_score, pixel_tiebreaker) using effective 16:9 height.

    Using max(width / 16, height / 9) * 9 treats CinemaScope cropped releases
    such as 1920x800 as 1080p and 3840x1600 as 2160p.
    """
    eff_height = max(width / 16.0, height / 9.0) * 9.0
    if eff_height >= 4000:
        tier = 4500.0
    elif eff_height >= 2000:
        tier = 4000.0
    elif eff_height >= 1350:
        tier = 3400.0
    elif eff_height >= 950:
        tier = 3000.0
    elif eff_height >= 650:
        tier = 2000.0
    elif eff_height >= 500:
        tier = 1200.0
    elif eff_height >= 400:
        tier = 1000.0
    else:
        tier = max(200.0, eff_height * 2.0)

    # Small tie-breaker for actual pixel count (e.g. uncropped vs slightly cropped)
    pixels = width * height
    pixel_bonus = min(80.0, pixels / 150_000.0)
    return tier, pixel_bonus


def score_video(track: TrackInfo, *, prefer_hdr: bool = True) -> TrackScore:
    """Score a video track by effective resolution, bitrate efficiency, HDR, and bit depth."""
    breakdown: dict[str, float] = {}

    if track.attached_pic:
        return TrackScore(total=-10_000.0, breakdown={"attached_pic_penalty": -10_000.0})

    if track.width and track.height:
        tier, pixel_bonus = _resolution_tier_score(track.width, track.height)
        breakdown["resolution_tier"] = tier
        breakdown["pixel_bonus"] = round(pixel_bonus, 2)
    else:
        breakdown["resolution_tier"] = 0.0

    # Bitrate scaled by codec efficiency and capped below a resolution tier jump
    if track.bitrate and track.bitrate > 0:
        eff_kbps = (track.bitrate / 1000.0) * _video_codec_efficiency(track)
        bitrate_score = min(450.0, math.log10(max(eff_kbps, 1.0)) * 95.0)
        breakdown["effective_bitrate"] = round(bitrate_score, 2)
    else:
        # Unknown bitrate gets neutral codec tie-breaker
        breakdown["codec_hint"] = round((_video_codec_efficiency(track) - 1.0) * 40.0, 2)

    # Bit depth bonus
    if track.bit_depth:
        if track.bit_depth >= 12:
            breakdown["bit_depth"] = 70.0
        elif track.bit_depth >= 10:
            breakdown["bit_depth"] = 50.0

    # HDR bonus
    if prefer_hdr and track.hdr_format:
        hdr_scores = {
            "dv": 180.0,
            "hdr10+": 150.0,
            "hdr10": 120.0,
            "hlg": 80.0,
        }
        hdr_bonus = hdr_scores.get(track.hdr_format.lower(), 60.0)
        breakdown["hdr"] = hdr_bonus

    # Small FPS tie-breaker (e.g. 60fps > 30fps, capped so film 23.976 isn't distorted much)
    if track.fps and track.fps > 0:
        breakdown["fps"] = round(min(20.0, track.fps / 4.0), 2)

    total = round(sum(breakdown.values()), 2)
    return TrackScore(total=total, breakdown=breakdown)


def _audio_codec_score(track: TrackInfo) -> float:
    text = _codec_key(track)
    # Lossless / object-based top tier
    if "truehd" in text or "mlp" in text:
        return 1050.0 if "atmos" in text else 1000.0
    if any(k in text for k in ("dts-hd ma", "dts-hd master", "dts:x", "dts-x", "a_dts/lossless")):
        return 1000.0
    if "flac" in text:
        return 960.0
    if any(k in text for k in ("pcm", "alac", "a_pcm")):
        return 940.0
    # High-bitrate lossy / modern tier
    if "dts-hd hra" in text or "dts-hd high" in text:
        return 820.0
    if any(k in text for k in ("eac3", "e-ac-3", "ec-3", "dd+", "dolby digital plus")):
        return 760.0 if "atmos" in text else 730.0
    if "dts" in text:
        return 700.0
    if "opus" in text:
        return 690.0
    # Standard lossy tier
    if any(k in text for k in ("ac3", "ac-3", "dolby digital")):
        return 600.0
    if "aac" in text:
        return 580.0
    if "vorbis" in text:
        return 500.0
    if "mp3" in text or "mpeg/l3" in text:
        return 420.0
    if "mp2" in text or "mpeg/l2" in text:
        return 350.0
    return 450.0


def score_audio(track: TrackInfo) -> TrackScore:
    """Score an audio track by codec quality, channels, bitrate, and sample rate."""
    breakdown: dict[str, float] = {}

    breakdown["codec"] = _audio_codec_score(track)

    # Channel layout tier
    channels = track.channels or 0
    if channels >= 8:
        breakdown["channels"] = 240.0
    elif channels >= 7:
        breakdown["channels"] = 210.0
    elif channels >= 6:
        breakdown["channels"] = 180.0
    elif channels >= 4:
        breakdown["channels"] = 120.0
    elif channels >= 3:
        breakdown["channels"] = 90.0
    elif channels == 2:
        breakdown["channels"] = 60.0
    elif channels == 1:
        breakdown["channels"] = 20.0

    # Bitrate bonus (log-capped)
    if track.bitrate and track.bitrate > 0:
        kbps = track.bitrate / 1000.0
        breakdown["bitrate"] = round(min(180.0, math.log10(max(kbps, 1.0)) * 50.0), 2)

    # Sample rate bonus
    if track.sample_rate:
        if track.sample_rate >= 96_000:
            breakdown["sample_rate"] = 25.0
        elif track.sample_rate >= 48_000:
            breakdown["sample_rate"] = 15.0
        elif track.sample_rate >= 44_100:
            breakdown["sample_rate"] = 10.0

    if track.default:
        breakdown["default_hint"] = 5.0

    if track.commentary:
        breakdown["commentary_penalty"] = -2000.0
    if track.visual_impaired:
        breakdown["visual_impaired_penalty"] = -1500.0

    total = round(sum(breakdown.values()), 2)
    return TrackScore(total=total, breakdown=breakdown)


def score_subtitle(track: TrackInfo) -> TrackScore:
    """Score a subtitle track by format quality and usability."""
    breakdown: dict[str, float] = {}
    text = _codec_key(track)

    if any(k in text for k in ("ass", "ssa", "substationalpha")):
        breakdown["format"] = 300.0
    elif any(k in text for k in ("subrip", "srt", "s_text/utf8")):
        breakdown["format"] = 260.0
    elif "webvtt" in text or "vtt" in text:
        breakdown["format"] = 220.0
    elif any(k in text for k in ("pgs", "hdmv", "s_hdmv/pgs")):
        breakdown["format"] = 180.0
    elif any(k in text for k in ("vobsub", "dvd_subtitle", "s_vobsub")):
        breakdown["format"] = 140.0
    else:
        breakdown["format"] = 100.0

    if track.hearing_impaired:
        breakdown["sdh_penalty"] = -40.0
    if track.commentary:
        breakdown["commentary_penalty"] = -1000.0
    if track.default:
        breakdown["default_hint"] = 2.0

    total = round(sum(breakdown.values()), 2)
    return TrackScore(total=total, breakdown=breakdown)
