"""Media inspection using mkvmerge -J and/or ffprobe."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from .exceptions import ProbeError
from .languages import detect_track_traits, infer_language_from_title, normalize_language
from .models import MediaInfo, SourceSlot, SubtitleKind, ToolPaths, TrackInfo, TrackType


def _parse_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        try:
            return int(float(str(value)))
        except (ValueError, TypeError):
            return None


def _parse_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _parse_rate(rate: str | None) -> float | None:
    """Parse FFmpeg rational frame rate like '24000/1001' or '25'."""
    if not rate or rate in ("0/0", "N/A"):
        return None
    if "/" in rate:
        num_s, den_s = rate.split("/", 1)
        num = _parse_float(num_s)
        den = _parse_float(den_s)
        if num is not None and den and den > 0:
            val = num / den
            return round(val, 3) if val > 0 else None
        return None
    val = _parse_float(rate)
    return round(val, 3) if val and val > 0 else None


def _parse_duration_str(text: str | None) -> float | None:
    """Parse duration strings like '01:23:45.678000000' into seconds."""
    if not text:
        return None
    direct = _parse_float(text)
    if direct is not None:
        return direct
    match = re.match(r"^\s*(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)", text)
    if match:
        hours, minutes, seconds = match.groups()
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return None


def _extract_tag_value(tags: dict[str, Any] | None, prefix: str) -> str | None:
    """Case-insensitive lookup of Matroska/FFprobe tags (e.g. 'BPS', 'BPS-eng')."""
    if not tags:
        return None
    prefix_l = prefix.lower()
    exact_match: str | None = None
    prefixed_match: str | None = None
    for k, v in tags.items():
        if v is None:
            continue
        kl = k.lower()
        if kl == prefix_l:
            exact_match = str(v)
        elif kl.startswith(f"{prefix_l}-") or kl.startswith(f"{prefix_l}_"):
            if prefixed_match is None:
                prefixed_match = str(v)
    return exact_match or prefixed_match


def _infer_bit_depth_from_pix_fmt(pix_fmt: str | None) -> int | None:
    if not pix_fmt:
        return None
    p = pix_fmt.lower()
    if any(t in p for t in ("p16", "16le", "16be")):
        return 16
    if any(t in p for t in ("p12", "12le", "12be")):
        return 12
    if any(t in p for t in ("p10", "10le", "10be")):
        return 10
    if any(t in p for t in ("yuv420p", "yuv422p", "yuv444p", "nv12", "bgr", "rgb")):
        return 8
    return None


def _detect_hdr_from_ffprobe_stream(stream: dict[str, Any]) -> str | None:
    side_data_list = stream.get("side_data_list") or []
    has_dv = False
    has_hdr10_plus = False
    for sd in side_data_list:
        sd_type = str(sd.get("side_data_type") or "").lower()
        if "dovi" in sd_type or "dolby vision" in sd_type:
            has_dv = True
        elif "hdr dynamic metadata" in sd_type or "smpte2094" in sd_type:
            has_hdr10_plus = True
    if has_dv:
        return "dv"
    if has_hdr10_plus:
        return "hdr10+"

    transfer = str(stream.get("color_transfer") or "").lower()
    if transfer == "smpte2084":
        return "hdr10"
    if transfer == "arib-std-b67":
        return "hlg"
    return None


def _detect_hdr_from_mkvmerge_props(props: dict[str, Any]) -> str | None:
    # Matroska Colour Transfer Characteristics: 16 = SMPTE ST 2084 (PQ), 18 = HLG
    color_transfer = _parse_int(props.get("color_transfer_characteristics"))
    if color_transfer == 16:
        return "hdr10"
    if color_transfer == 18:
        return "hlg"
    return None


def _classify_subtitle_kind(
    *,
    forced: bool,
    hearing_impaired: bool,
    commentary: bool,
) -> SubtitleKind:
    if commentary:
        return SubtitleKind.COMMENTARY
    if forced:
        return SubtitleKind.FORCED
    if hearing_impaired:
        return SubtitleKind.SDH
    return SubtitleKind.FULL


def _resolve_language_and_flags(
    *,
    raw_ietf: str | None,
    raw_lang: str | None,
    name: str | None,
    flag_forced: bool,
    flag_commentary: bool,
    flag_hearing_impaired: bool,
    flag_visual_impaired: bool,
    infer_language: bool,
) -> tuple[str, str | None, bool, bool, bool, bool, bool]:
    language_raw = raw_ietf or raw_lang
    language = normalize_language(language_raw)
    inferred = False
    if language == "und" and infer_language:
        guessed = infer_language_from_title(name)
        if guessed:
            language = guessed
            inferred = True
    forced, commentary, hi, vi = detect_track_traits(
        name,
        flag_forced=flag_forced,
        flag_commentary=flag_commentary,
        flag_hearing_impaired=flag_hearing_impaired,
        flag_visual_impaired=flag_visual_impaired,
    )
    return language, language_raw, inferred, forced, commentary, hi, vi


def probe_ffprobe(
    path: Path,
    source_slot: SourceSlot,
    ffprobe_path: Path,
    *,
    infer_language: bool = True,
) -> MediaInfo:
    """Inspect a media file using `ffprobe` JSON output."""
    path = Path(path)
    if not path.is_file():
        raise ProbeError(f"Input file not found: {path}", path=str(path))

    cmd = [
        str(ffprobe_path),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        str(path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except OSError as exc:
        raise ProbeError(f"Failed to execute ffprobe: {exc}", path=str(path)) from exc

    if proc.returncode != 0:
        raise ProbeError(
            f"ffprobe failed for '{path}': {proc.stderr.strip() or 'unknown error'}",
            path=str(path),
            returncode=proc.returncode,
            stderr=proc.stderr,
        )

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"Invalid JSON from ffprobe for '{path}': {exc}", path=str(path)) from exc

    fmt = data.get("format") or {}
    duration_seconds = _parse_float(fmt.get("duration"))
    file_size = _parse_int(fmt.get("size")) or path.stat().st_size
    container_bitrate = _parse_int(fmt.get("bit_rate"))
    chapters = data.get("chapters") or []

    tracks: list[TrackInfo] = []
    type_counts: dict[TrackType, int] = {
        TrackType.VIDEO: 0,
        TrackType.AUDIO: 0,
        TrackType.SUBTITLE: 0,
    }
    attachment_count = 0

    for stream in data.get("streams") or []:
        codec_type = str(stream.get("codec_type") or "").lower()
        if codec_type == "attachment":
            attachment_count += 1
            continue
        if codec_type == "video":
            track_type = TrackType.VIDEO
        elif codec_type == "audio":
            track_type = TrackType.AUDIO
        elif codec_type == "subtitle":
            track_type = TrackType.SUBTITLE
        else:
            continue

        type_idx = type_counts[track_type]
        type_counts[track_type] += 1

        tags = stream.get("tags") or {}
        disposition = stream.get("disposition") or {}
        attached_pic = bool(disposition.get("attached_pic"))
        title = tags.get("title") or tags.get("TITLE")
        if title is not None:
            title = str(title)

        lang, lang_raw, lang_inferred, forced, commentary, hi, vi = _resolve_language_and_flags(
            raw_ietf=None,
            raw_lang=tags.get("language") or tags.get("LANGUAGE"),
            name=title,
            flag_forced=bool(disposition.get("forced")),
            flag_commentary=bool(disposition.get("comment")),
            flag_hearing_impaired=bool(disposition.get("hearing_impaired")),
            flag_visual_impaired=bool(disposition.get("visual_impaired")),
            infer_language=infer_language,
        )

        bitrate = _parse_int(stream.get("bit_rate"))
        if bitrate is None:
            bitrate = _parse_int(_extract_tag_value(tags, "BPS"))
        track_dur = _parse_float(stream.get("duration")) or _parse_duration_str(
            _extract_tag_value(tags, "DURATION")
        )
        if bitrate is None and track_dur and track_dur > 0:
            num_bytes = _parse_int(_extract_tag_value(tags, "NUMBER_OF_BYTES"))
            if num_bytes and num_bytes > 0:
                bitrate = int((num_bytes * 8) / track_dur)

        codec_name = str(stream.get("codec_name") or "unknown")
        codec_id = stream.get("codec_tag_string")
        if codec_id in (None, "[0][0][0][0]", ""):
            codec_id = stream.get("profile")

        width: int | None = None
        height: int | None = None
        fps: float | None = None
        bit_depth: int | None = None
        hdr_format: str | None = None
        channels: int | None = None
        channel_layout: str | None = None
        sample_rate: int | None = None
        sub_kind: SubtitleKind | None = None

        if track_type == TrackType.VIDEO:
            width = _parse_int(stream.get("width"))
            height = _parse_int(stream.get("height"))
            fps = _parse_rate(stream.get("avg_frame_rate")) or _parse_rate(
                stream.get("r_frame_rate")
            )
            bit_depth = _parse_int(stream.get("bits_per_raw_sample")) or _infer_bit_depth_from_pix_fmt(
                stream.get("pix_fmt")
            )
            hdr_format = _detect_hdr_from_ffprobe_stream(stream)
        elif track_type == TrackType.AUDIO:
            channels = _parse_int(stream.get("channels"))
            channel_layout = stream.get("channel_layout")
            sample_rate = _parse_int(stream.get("sample_rate"))
            # Preserve Atmos/DTS-HD profile distinction if present in profile string
            profile = str(stream.get("profile") or "")
            if profile and profile.lower() not in codec_name.lower():
                codec_name = f"{codec_name} ({profile})"
        else:
            sub_kind = _classify_subtitle_kind(
                forced=forced,
                hearing_impaired=hi,
                commentary=commentary,
            )

        tracks.append(
            TrackInfo(
                source_slot=source_slot,
                source_path=path,
                track_id=int(stream.get("index", type_idx)),
                type_index=type_idx,
                track_type=track_type,
                codec=codec_name,
                codec_id=str(codec_id) if codec_id else None,
                language=lang,
                language_raw=str(lang_raw) if lang_raw else None,
                language_inferred=lang_inferred,
                name=title,
                default=bool(disposition.get("default")),
                forced=forced,
                commentary=commentary,
                hearing_impaired=hi,
                visual_impaired=vi,
                attached_pic=attached_pic,
                width=width,
                height=height,
                fps=fps,
                bitrate=bitrate,
                bit_depth=bit_depth,
                hdr_format=hdr_format,
                channels=channels,
                channel_layout=str(channel_layout) if channel_layout else None,
                sample_rate=sample_rate,
                duration_seconds=track_dur or duration_seconds,
                subtitle_kind=sub_kind,
            )
        )

    # Fallback: if a single non-attached_pic video track lacks bitrate, estimate from container bitrate
    real_videos = [t for t in tracks if t.track_type == TrackType.VIDEO and not t.attached_pic]
    if len(real_videos) == 1 and real_videos[0].bitrate is None and container_bitrate:
        known_audio_bps = sum(
            t.bitrate or 0 for t in tracks if t.track_type == TrackType.AUDIO
        )
        est = max(0, container_bitrate - known_audio_bps)
        if est > 0:
            v = real_videos[0]
            idx = tracks.index(v)
            tracks[idx] = TrackInfo(**{**v.__dict__, "bitrate": est})

    return MediaInfo(
        path=path,
        source_slot=source_slot,
        duration_seconds=duration_seconds,
        file_size_bytes=file_size,
        container_bitrate=container_bitrate,
        tracks=tracks,
        has_chapters=len(chapters) > 0,
        chapter_count=len(chapters),
        has_attachments=attachment_count > 0,
        attachment_count=attachment_count,
        probed_by="ffprobe",
    )


def _enrich_with_ffprobe(media: MediaInfo, ffprobe_path: Path) -> MediaInfo:
    """Fill missing bitrate, bit_depth, or hdr_format values from ffprobe if counts match."""
    needs_enrichment = any(
        t.track_type == TrackType.VIDEO
        and not t.attached_pic
        and (t.bitrate is None or t.bit_depth is None or t.hdr_format is None)
        for t in media.tracks
    ) or any(
        t.track_type == TrackType.AUDIO and t.bitrate is None for t in media.tracks
    )
    if not needs_enrichment:
        return media

    try:
        fp_media = probe_ffprobe(media.path, media.source_slot, ffprobe_path, infer_language=False)
    except ProbeError:
        return media

    updated_tracks = list(media.tracks)
    for t_type in (TrackType.VIDEO, TrackType.AUDIO):
        mkv_list = [(i, t) for i, t in enumerate(updated_tracks) if t.track_type == t_type]
        fp_list = fp_media.tracks_of_type(t_type)
        if len(mkv_list) != len(fp_list):
            continue
        for (idx, mkv_t), fp_t in zip(mkv_list, fp_list):
            updates: dict[str, Any] = {}
            if mkv_t.bitrate is None and fp_t.bitrate is not None:
                updates["bitrate"] = fp_t.bitrate
            if mkv_t.bit_depth is None and fp_t.bit_depth is not None:
                updates["bit_depth"] = fp_t.bit_depth
            if mkv_t.hdr_format is None and fp_t.hdr_format is not None:
                updates["hdr_format"] = fp_t.hdr_format
            if fp_t.hdr_format in ("dv", "hdr10+") and mkv_t.hdr_format not in ("dv", "hdr10+"):
                updates["hdr_format"] = fp_t.hdr_format
            if updates:
                updated_tracks[idx] = TrackInfo(**{**mkv_t.__dict__, **updates})

    return MediaInfo(
        path=media.path,
        source_slot=media.source_slot,
        duration_seconds=media.duration_seconds or fp_media.duration_seconds,
        file_size_bytes=media.file_size_bytes,
        container_bitrate=media.container_bitrate or fp_media.container_bitrate,
        tracks=updated_tracks,
        has_chapters=media.has_chapters or fp_media.has_chapters,
        chapter_count=max(media.chapter_count, fp_media.chapter_count),
        has_attachments=media.has_attachments or fp_media.has_attachments,
        attachment_count=max(media.attachment_count, fp_media.attachment_count),
        probed_by=f"{media.probed_by}+ffprobe",
    )


def probe_mkvmerge(
    path: Path,
    source_slot: SourceSlot,
    mkvmerge_path: Path,
    *,
    infer_language: bool = True,
    ffprobe_path: Path | None = None,
) -> MediaInfo:
    """Inspect a media file using `mkvmerge -J` JSON identification output."""
    path = Path(path)
    if not path.is_file():
        raise ProbeError(f"Input file not found: {path}", path=str(path))

    cmd = [str(mkvmerge_path), "-J", str(path)]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except OSError as exc:
        raise ProbeError(f"Failed to execute mkvmerge: {exc}", path=str(path)) from exc

    # mkvmerge returns 0 on success, 1 on warnings (still valid JSON), 2 on errors
    if proc.returncode not in (0, 1):
        raise ProbeError(
            f"mkvmerge -J failed for '{path}': {(proc.stderr or proc.stdout).strip() or 'unknown error'}",
            path=str(path),
            returncode=proc.returncode,
            stderr=proc.stderr,
        )

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"Invalid JSON from mkvmerge for '{path}': {exc}", path=str(path)) from exc

    container = data.get("container") or {}
    c_props = container.get("properties") or {}
    duration_ns = _parse_float(c_props.get("duration"))
    duration_seconds = duration_ns / 1_000_000_000.0 if duration_ns and duration_ns > 0 else None
    file_size = path.stat().st_size
    container_bitrate = (
        int((file_size * 8) / duration_seconds) if duration_seconds and duration_seconds > 0 else None
    )

    chapters = data.get("chapters") or []
    chapter_count = sum(int(c.get("num_entries", 0)) for c in chapters if isinstance(c, dict))
    attachments = data.get("attachments") or []

    tracks: list[TrackInfo] = []
    type_counts: dict[TrackType, int] = {
        TrackType.VIDEO: 0,
        TrackType.AUDIO: 0,
        TrackType.SUBTITLE: 0,
    }

    for raw_track in data.get("tracks") or []:
        t_type_str = str(raw_track.get("type") or "").lower()
        if t_type_str == "video":
            track_type = TrackType.VIDEO
        elif t_type_str == "audio":
            track_type = TrackType.AUDIO
        elif t_type_str in ("subtitles", "subtitle"):
            track_type = TrackType.SUBTITLE
        else:
            continue

        type_idx = type_counts[track_type]
        type_counts[track_type] += 1

        props = raw_track.get("properties") or {}
        title = props.get("track_name")
        if title is not None:
            title = str(title)

        lang, lang_raw, lang_inferred, forced, commentary, hi, vi = _resolve_language_and_flags(
            raw_ietf=props.get("language_ietf"),
            raw_lang=props.get("language"),
            name=title,
            flag_forced=bool(props.get("forced_track")),
            flag_commentary=bool(props.get("flag_commentary")),
            flag_hearing_impaired=bool(props.get("flag_hearing_impaired")),
            flag_visual_impaired=bool(props.get("flag_visual_impaired")),
            infer_language=infer_language,
        )

        bitrate = _parse_int(props.get("tag_bps"))
        track_dur = _parse_duration_str(props.get("tag_duration"))
        if bitrate is None and track_dur and track_dur > 0:
            num_bytes = _parse_int(props.get("tag_number_of_bytes"))
            if num_bytes and num_bytes > 0:
                bitrate = int((num_bytes * 8) / track_dur)

        codec_name = str(raw_track.get("codec") or "unknown")
        codec_id = props.get("codec_id")

        width: int | None = None
        height: int | None = None
        fps: float | None = None
        bit_depth: int | None = None
        hdr_format: str | None = None
        channels: int | None = None
        sample_rate: int | None = None
        sub_kind: SubtitleKind | None = None

        if track_type == TrackType.VIDEO:
            dims = str(props.get("pixel_dimensions") or "")
            if "x" in dims:
                w_s, h_s = dims.split("x", 1)
                width = _parse_int(w_s)
                height = _parse_int(h_s)
            default_dur_ns = _parse_float(props.get("default_duration"))
            if default_dur_ns and default_dur_ns > 0:
                fps = round(1_000_000_000.0 / default_dur_ns, 3)
            bit_depth = _parse_int(props.get("color_bits_per_channel"))
            hdr_format = _detect_hdr_from_mkvmerge_props(props)
        elif track_type == TrackType.AUDIO:
            channels = _parse_int(props.get("audio_channels"))
            sample_rate = _parse_int(props.get("audio_sampling_frequency"))
        else:
            sub_kind = _classify_subtitle_kind(
                forced=forced,
                hearing_impaired=hi,
                commentary=commentary,
            )

        tracks.append(
            TrackInfo(
                source_slot=source_slot,
                source_path=path,
                track_id=int(raw_track.get("id", type_idx)),
                type_index=type_idx,
                track_type=track_type,
                codec=codec_name,
                codec_id=str(codec_id) if codec_id else None,
                language=lang,
                language_raw=str(lang_raw) if lang_raw else None,
                language_inferred=lang_inferred,
                name=title,
                default=bool(props.get("default_track")),
                forced=forced,
                commentary=commentary,
                hearing_impaired=hi,
                visual_impaired=vi,
                attached_pic=False,
                width=width,
                height=height,
                fps=fps,
                bitrate=bitrate,
                bit_depth=bit_depth,
                hdr_format=hdr_format,
                channels=channels,
                channel_layout=None,
                sample_rate=sample_rate,
                duration_seconds=track_dur or duration_seconds,
                subtitle_kind=sub_kind,
            )
        )

    media = MediaInfo(
        path=path,
        source_slot=source_slot,
        duration_seconds=duration_seconds,
        file_size_bytes=file_size,
        container_bitrate=container_bitrate,
        tracks=tracks,
        has_chapters=chapter_count > 0 or len(chapters) > 0,
        chapter_count=chapter_count,
        has_attachments=len(attachments) > 0,
        attachment_count=len(attachments),
        probed_by="mkvmerge",
    )

    if ffprobe_path is not None:
        media = _enrich_with_ffprobe(media, ffprobe_path)

    return media


def probe_file(
    path: str | Path,
    source_slot: SourceSlot,
    backend: str,
    tool_paths: ToolPaths,
    *,
    infer_language: bool = True,
) -> MediaInfo:
    """Unified probe entry point dispatching to mkvmerge or ffprobe."""
    file_path = Path(path)
    if backend == "mkvmerge":
        if tool_paths.mkvmerge is None:
            raise ProbeError("mkvmerge path is required for mkvmerge backend", path=str(file_path))
        return probe_mkvmerge(
            file_path,
            source_slot,
            tool_paths.mkvmerge,
            infer_language=infer_language,
            ffprobe_path=tool_paths.ffprobe,
        )
    if tool_paths.ffprobe is None:
        raise ProbeError("ffprobe path is required for ffmpeg backend", path=str(file_path))
    return probe_ffprobe(
        file_path,
        source_slot,
        tool_paths.ffprobe,
        infer_language=infer_language,
    )
