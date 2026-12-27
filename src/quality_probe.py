"""Real video and audio quality inspection via ffprobe and HLS playlist parsing."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from i18n import AppError, AppValueError
from tools.merger.mkv_merger.tools import find_tool

from .config import DEFAULT_USER_AGENT, AppConfig, get_language_profile
from .extractor_bridge import extract_streams_for_languages
from .resolver import resolve_episode_sources, select_target_languages

_HLS_STREAM_INF_RE = re.compile(r"^#EXT-X-STREAM-INF:(.+)$", re.IGNORECASE)
_HLS_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("([^"]*)"|[^,]*)')


def resolution_label_for(width: int | None, height: int | None) -> str:
    """Map pixel dimensions to a standard label (handles CinemaScope like 1920x800 -> 1080p)."""
    w = int(width or 0)
    h = int(height or 0)
    if w <= 0 and h <= 0:
        return "unknown"
    effective_h = max(h, round(w * 9 / 16)) if w > 0 else h
    if effective_h >= 2100 or w >= 3800:
        return "2160p"
    if effective_h >= 1400 or w >= 2500:
        return "1440p"
    if effective_h >= 1020 or w >= 1880:
        return "1080p"
    if effective_h >= 680 or w >= 1240:
        return "720p"
    if effective_h >= 540:
        return "576p"
    if effective_h >= 450:
        return "480p"
    if effective_h >= 320:
        return "360p"
    return f"{h}p" if h > 0 else f"{w}w"


def _parse_fps(raw_rate: Any) -> float | None:
    if not raw_rate:
        return None
    text = str(raw_rate).strip()
    if "/" in text:
        num_s, den_s = text.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            if den > 0 and num > 0:
                return round(num / den, 3)
        except ValueError:
            return None
        return None
    try:
        val = float(text)
        return round(val, 3) if val > 0 else None
    except ValueError:
        return None


def _parse_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = int(float(str(raw).strip()))
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


def _parse_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(str(raw).strip())
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


def _infer_bit_depth(pix_fmt: str | None, bits_raw: Any) -> int | None:
    bits = _parse_int(bits_raw)
    if bits in (8, 10, 12, 16):
        return bits
    fmt = (pix_fmt or "").lower()
    if "12le" in fmt or "12be" in fmt or "p12" in fmt:
        return 12
    if "10le" in fmt or "10be" in fmt or "p010" in fmt or "p10" in fmt:
        return 10
    if fmt:
        return 8
    return None


def _infer_hdr(stream: dict[str, Any]) -> str | None:
    side_data = stream.get("side_data_list") or []
    for entry in side_data:
        if not isinstance(entry, dict):
            continue
        sd_type = str(entry.get("side_data_type") or "").lower()
        if "dovi" in sd_type or "dolby vision" in sd_type:
            return "DV"
        if "hdr10+" in sd_type or "dynamic hdr" in sd_type:
            return "HDR10+"
    transfer = str(stream.get("color_transfer") or "").lower()
    if transfer == "smpte2084":
        return "HDR10"
    if transfer == "arib-std-b67":
        return "HLG"
    return None


def _format_video_summary(
    resolution_label: str,
    codec: str,
    fps: float | None,
    bitrate_kbps: int | None,
    bit_depth: int | None,
    hdr: str | None,
) -> str:
    parts = [resolution_label]
    if codec:
        parts.append(codec.upper())
    if hdr:
        parts.append(hdr)
    elif bit_depth and bit_depth > 8:
        parts.append(f"{bit_depth}-bit")
    if fps:
        parts.append(f"{fps:g}fps")
    if bitrate_kbps:
        if bitrate_kbps >= 1000:
            parts.append(f"{bitrate_kbps / 1000:.1f} Mbps")
        else:
            parts.append(f"{bitrate_kbps} kbps")
    return " ".join(parts)


def _format_audio_summary(
    codec: str,
    channels: int | None,
    channel_layout: str | None,
    sample_rate_hz: int | None,
    bitrate_kbps: int | None,
    language: str,
) -> str:
    parts: list[str] = []
    if codec:
        parts.append(codec.upper())
    if channel_layout:
        parts.append(channel_layout)
    elif channels:
        ch_map = {1: "1.0", 2: "2.0", 6: "5.1", 8: "7.1"}
        parts.append(ch_map.get(channels, f"{channels}ch"))
    if bitrate_kbps:
        parts.append(f"{bitrate_kbps} kbps")
    if sample_rate_hz:
        khz = sample_rate_hz / 1000.0
        parts.append(f"{khz:g} kHz")
    if language and language != "und":
        parts.append(f"[{language}]")
    return " ".join(parts)


@dataclass(frozen=True)
class VideoQuality:
    width: int | None
    height: int | None
    resolution_label: str
    codec: str
    fps: float | None = None
    bitrate_kbps: int | None = None
    bit_depth: int | None = None
    hdr: str | None = None
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AudioQuality:
    codec: str
    channels: int | None = None
    channel_layout: str | None = None
    sample_rate_hz: int | None = None
    bitrate_kbps: int | None = None
    language: str = "und"
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VariantQuality:
    lang_code: str
    label: str
    hoster: str
    stream_url: str
    duration_seconds: float | None = None
    video: VideoQuality | None = None
    audio: list[AudioQuality] = field(default_factory=list)
    hls_variants: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "lang_code": self.lang_code,
            "label": self.label,
            "hoster": self.hoster,
            "stream_url": self.stream_url,
            "duration_seconds": self.duration_seconds,
            "video": self.video.to_dict() if self.video else None,
            "audio": [a.to_dict() for a in self.audio],
            "hls_variants": list(self.hls_variants),
            "error": self.error,
        }


@dataclass(frozen=True)
class EpisodeQualityReport:
    target: str
    source_type: str  # "episode" | "file"
    variants: list[VariantQuality] = field(default_factory=list)
    best_video: VideoQuality | None = None
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "source_type": self.source_type,
            "variants": [v.to_dict() for v in self.variants],
            "best_video": self.best_video.to_dict() if self.best_video else None,
            "errors": list(self.errors),
        }


def parse_hls_master_variants(m3u8_text: str) -> list[dict[str, Any]]:
    """Parse HLS ``#EXT-X-STREAM-INF`` tiers sorted descending by resolution and bandwidth."""
    variants: list[dict[str, Any]] = []
    seen: set[tuple[int | None, int | None, int | None, str]] = set()
    for raw_line in (m3u8_text or "").splitlines():
        line = raw_line.strip()
        match = _HLS_STREAM_INF_RE.match(line)
        if not match:
            continue
        attrs: dict[str, str] = {}
        for attr_match in _HLS_ATTR_RE.finditer(match.group(1)):
            key = attr_match.group(1).upper()
            val = attr_match.group(3) if attr_match.group(3) is not None else attr_match.group(2)
            attrs[key] = val.strip()

        width: int | None = None
        height: int | None = None
        res_raw = attrs.get("RESOLUTION", "")
        if "x" in res_raw.lower():
            w_s, h_s = res_raw.lower().split("x", 1)
            width = _parse_int(w_s)
            height = _parse_int(h_s)

        bandwidth = _parse_int(attrs.get("BANDWIDTH") or attrs.get("AVERAGE-BANDWIDTH"))
        bitrate_kbps = round(bandwidth / 1000) if bandwidth else None
        fps = _parse_float(attrs.get("FRAME-RATE"))
        codecs = attrs.get("CODECS", "")
        dedupe_key = (width, height, bitrate_kbps, codecs)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)

        variants.append(
            {
                "width": width,
                "height": height,
                "resolution_label": resolution_label_for(width, height),
                "bitrate_kbps": bitrate_kbps,
                "fps": fps,
                "codecs": codecs,
            }
        )

    variants.sort(
        key=lambda v: (
            int(v["height"] or 0),
            int(v["width"] or 0),
            int(v["bitrate_kbps"] or 0),
        ),
        reverse=True,
    )
    return variants


def _video_from_stream(stream: dict[str, Any], format_bitrate: int | None) -> VideoQuality:
    width = _parse_int(stream.get("width"))
    height = _parse_int(stream.get("height"))
    res_label = resolution_label_for(width, height)
    codec = str(stream.get("codec_name") or "").strip().lower()
    fps = _parse_fps(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
    raw_bps = _parse_int(stream.get("bit_rate"))
    if raw_bps is None:
        tags = stream.get("tags") or {}
        if isinstance(tags, dict):
            raw_bps = _parse_int(tags.get("BPS") or tags.get("BPS-eng"))
    if raw_bps is None and format_bitrate:
        raw_bps = format_bitrate
    bitrate_kbps = round(raw_bps / 1000) if raw_bps else None
    bit_depth = _infer_bit_depth(stream.get("pix_fmt"), stream.get("bits_per_raw_sample"))
    hdr = _infer_hdr(stream)
    summary = _format_video_summary(res_label, codec, fps, bitrate_kbps, bit_depth, hdr)
    return VideoQuality(
        width=width,
        height=height,
        resolution_label=res_label,
        codec=codec,
        fps=fps,
        bitrate_kbps=bitrate_kbps,
        bit_depth=bit_depth,
        hdr=hdr,
        summary=summary,
    )


def _audio_from_stream(stream: dict[str, Any]) -> AudioQuality:
    codec = str(stream.get("codec_name") or "").strip().lower()
    channels = _parse_int(stream.get("channels"))
    channel_layout = str(stream.get("channel_layout") or "").strip() or None
    sample_rate_hz = _parse_int(stream.get("sample_rate"))
    raw_bps = _parse_int(stream.get("bit_rate"))
    tags = stream.get("tags") or {}
    language = "und"
    if isinstance(tags, dict):
        if raw_bps is None:
            raw_bps = _parse_int(tags.get("BPS") or tags.get("BPS-eng"))
        raw_lang = str(tags.get("language") or "").strip().lower()
        if raw_lang:
            language = raw_lang
    bitrate_kbps = round(raw_bps / 1000) if raw_bps else None
    summary = _format_audio_summary(codec, channels, channel_layout, sample_rate_hz, bitrate_kbps, language)
    return AudioQuality(
        codec=codec,
        channels=channels,
        channel_layout=channel_layout,
        sample_rate_hz=sample_rate_hz,
        bitrate_kbps=bitrate_kbps,
        language=language,
        summary=summary,
    )


def _pick_best_video(videos: list[VideoQuality]) -> VideoQuality | None:
    if not videos:
        return None
    return max(
        videos,
        key=lambda v: (
            int(v.height or 0) * int(v.width or 0),
            int(v.bitrate_kbps or 0),
            float(v.fps or 0.0),
        ),
    )


def probe_media_stream(
    source: str,
    *,
    referer: str | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Run ``ffprobe`` against a local file path or stream URL and return parsed quality metadata."""
    ffprobe_path = find_tool("ffprobe")
    if ffprobe_path is None:
        raise AppError(
            "errors.probe.ffprobe_missing",
            "ffprobe was not found. Install FFmpeg (e.g. 'winget install Gyan.FFmpeg').",
            http_status=500,
            error_type="probe_error",
        )

    is_remote = source.lower().startswith(("http://", "https://"))
    cmd: list[str] = [
        str(ffprobe_path),
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
    ]
    if is_remote:
        cmd.extend(["-user_agent", DEFAULT_USER_AGENT])
        if referer:
            cmd.extend(["-headers", f"Referer: {referer}\r\n"])
    cmd.append(source)

    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(5.0, float(timeout)),
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AppError(
            "errors.probe.ffprobe_failed",
            f"ffprobe failed: {exc}",
            {"detail": str(exc)},
            http_status=500,
            error_type="probe_error",
        ) from exc

    if completed.returncode != 0:
        lines = [ln.strip() for ln in (completed.stderr or completed.stdout or "").splitlines() if ln.strip()]
        detail = lines[-1] if lines else f"exit code {completed.returncode}"
        raise AppError(
            "errors.probe.ffprobe_failed",
            f"ffprobe failed: {detail}",
            {"detail": detail},
            http_status=500,
            error_type="probe_error",
        )

    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise AppError(
            "errors.probe.ffprobe_failed",
            f"ffprobe returned invalid JSON: {exc}",
            {"detail": str(exc)},
            http_status=500,
            error_type="probe_error",
        ) from exc

    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    duration = _parse_float(fmt.get("duration"))
    fmt_bitrate = _parse_int(fmt.get("bit_rate"))
    raw_streams = payload.get("streams") if isinstance(payload.get("streams"), list) else []

    video_models: list[VideoQuality] = []
    audio_models: list[AudioQuality] = []
    for st in raw_streams:
        if not isinstance(st, dict):
            continue
        codec_type = str(st.get("codec_type") or "").lower()
        disposition = st.get("disposition") if isinstance(st.get("disposition"), dict) else {}
        if codec_type == "video" and not disposition.get("attached_pic"):
            video_models.append(_video_from_stream(st, fmt_bitrate if len(raw_streams) <= 2 else None))
        elif codec_type == "audio":
            audio_models.append(_audio_from_stream(st))

    best_video = _pick_best_video(video_models)
    hls_variants: list[dict[str, Any]] = []
    if len(video_models) > 1:
        seen_tiers: set[tuple[int | None, int | None, int | None, str]] = set()
        for vm in sorted(
            video_models,
            key=lambda v: (int(v.height or 0), int(v.width or 0), int(v.bitrate_kbps or 0)),
            reverse=True,
        ):
            key = (vm.width, vm.height, vm.bitrate_kbps, vm.codec)
            if key not in seen_tiers:
                seen_tiers.add(key)
                hls_variants.append(vm.to_dict())

    return {
        "duration_seconds": duration,
        "video": best_video,
        "audio": audio_models,
        "hls_variants": hls_variants,
    }


def probe_local_file(path: Path | str) -> EpisodeQualityReport:
    """Inspect real video and audio specs of a local media file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise AppValueError(
            "errors.probe.file_not_found",
            f"File not found: {file_path}",
            {"path": str(file_path)},
        )

    info = probe_media_stream(str(file_path))
    variant = VariantQuality(
        lang_code="file",
        label=file_path.name,
        hoster="local",
        stream_url=str(file_path),
        duration_seconds=info["duration_seconds"],
        video=info["video"],
        audio=info["audio"],
        hls_variants=info["hls_variants"],
    )
    return EpisodeQualityReport(
        target=str(file_path),
        source_type="file",
        variants=[variant],
        best_video=info["video"],
        errors=[],
    )


def probe_episode(
    url: str,
    config: AppConfig,
    *,
    all_languages: bool = True,
    lang: str = "en",
) -> EpisodeQualityReport:
    """Resolve an episode URL, extract stream manifests, and probe real quality via ffprobe."""
    sources = resolve_episode_sources(url, config)
    if all_languages:
        available = [code for code, items in sources.by_language.items() if items]
        ordered = [c for c in config.preferred_languages if c in available]
        target_languages = ordered + [c for c in sorted(available) if c not in config.preferred_languages]
    else:
        target_languages = select_target_languages(sources.by_language, config)

    extraction = extract_streams_for_languages(
        target_languages,
        sources.by_language,
        config,
        lang=lang,
    )

    variants: list[VariantQuality] = []
    errors = list(extraction.errors)
    videos: list[VideoQuality] = []

    for extracted in extraction.streams:
        profile = get_language_profile(extracted.lang_code)
        try:
            info = probe_media_stream(
                extracted.stream_url,
                referer=extracted.page_url,
                timeout=config.extractor_timeout,
            )
            video: VideoQuality | None = info["video"]
            if video is not None:
                videos.append(video)
            variants.append(
                VariantQuality(
                    lang_code=profile.code,
                    label=profile.label,
                    hoster=extracted.hoster,
                    stream_url=extracted.stream_url,
                    duration_seconds=info["duration_seconds"],
                    video=video,
                    audio=info["audio"],
                    hls_variants=info["hls_variants"],
                )
            )
        except Exception as exc:
            err_text = exc.localize(lang) if isinstance(exc, AppError) else str(exc)
            errors.append(f"{profile.label}/{extracted.hoster}: {err_text}")
            variants.append(
                VariantQuality(
                    lang_code=profile.code,
                    label=profile.label,
                    hoster=extracted.hoster,
                    stream_url=extracted.stream_url,
                    error=err_text,
                )
            )

    return EpisodeQualityReport(
        target=url,
        source_type="episode",
        variants=variants,
        best_video=_pick_best_video(videos),
        errors=errors,
    )


def format_quality_report(report: EpisodeQualityReport) -> str:
    """Format an EpisodeQualityReport as readable multi-line terminal output."""
    lines = [f"Quality report ({report.source_type}): {report.target}"]
    if report.best_video is not None:
        lines.append(f"  Best video: {report.best_video.summary}")
    if not report.variants:
        lines.append("  No playable stream variants found.")
    for v in report.variants:
        header = f"  - {v.label} ({v.hoster})"
        if v.duration_seconds:
            mins, secs = divmod(int(round(v.duration_seconds)), 60)
            header += f" [{mins}:{secs:02d}]"
        if v.error:
            lines.append(f"{header}: ERROR — {v.error}")
            continue
        lines.append(header)
        if v.video:
            lines.append(f"      Video: {v.video.summary}")
        else:
            lines.append("      Video: (none)")
        if v.audio:
            for idx, aud in enumerate(v.audio, start=1):
                lines.append(f"      Audio #{idx}: {aud.summary}")
        else:
            lines.append("      Audio: (none)")
        if len(v.hls_variants) > 1:
            tiers = ", ".join(
                str(t.get("summary") or t.get("resolution_label") or "?")
                for t in v.hls_variants
            )
            lines.append(f"      Tiers: {tiers}")
    if report.errors:
        lines.append("  Notes:")
        for err in report.errors:
            lines.append(f"    ! {err}")
    return "\n".join(lines)
