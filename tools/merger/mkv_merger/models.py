"""Typed data models and configuration for mkv_merger."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Literal

from .languages import normalize_language

BackendChoice = Literal["auto", "mkvmerge", "ffmpeg"]
DurationMismatchPolicy = Literal["warn", "error", "ignore"]


class TrackType(str, Enum):
    """Supported Matroska track types."""

    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLE = "subtitle"


class SubtitleKind(str, Enum):
    """Semantic classification for subtitle tracks."""

    FULL = "full"
    FORCED = "forced"
    SDH = "sdh"
    COMMENTARY = "commentary"


class SourceSlot(str, Enum):
    """Identifies which of the two input files a track belongs to."""

    FILE_A = "A"
    FILE_B = "B"


@dataclass(frozen=True)
class TrackInfo:
    """Normalized metadata for a single video, audio, or subtitle track."""

    source_slot: SourceSlot
    source_path: Path
    track_id: int  # mkvmerge track ID or ffprobe stream index
    type_index: int  # 0-based index within track_type
    track_type: TrackType
    codec: str
    codec_id: str | None = None
    language: str = "und"  # canonical ISO 639-2/T
    language_raw: str | None = None
    language_inferred: bool = False
    name: str | None = None
    default: bool = False
    forced: bool = False
    commentary: bool = False
    hearing_impaired: bool = False
    visual_impaired: bool = False
    attached_pic: bool = False
    # Video properties
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    bitrate: int | None = None  # bits per second
    bit_depth: int | None = None
    hdr_format: str | None = None  # "dv", "hdr10+", "hdr10", "hlg", or None
    # Audio properties
    channels: int | None = None
    channel_layout: str | None = None
    sample_rate: int | None = None  # Hz
    # Common
    duration_seconds: float | None = None
    subtitle_kind: SubtitleKind | None = None

    @property
    def is_ass_subtitle(self) -> bool:
        """Return True if this track is an ASS/SSA subtitle."""
        if self.track_type != TrackType.SUBTITLE:
            return False
        haystack = f"{self.codec} {self.codec_id or ''}".lower()
        return any(token in haystack for token in ("ass", "ssa", "substationalpha"))

    def describe(self) -> str:
        """Return a concise single-line human-readable description."""
        parts: list[str] = [f"[{self.source_slot.value}#{self.track_id}]", self.codec]
        if self.track_type == TrackType.VIDEO:
            if self.width and self.height:
                parts.append(f"{self.width}x{self.height}")
            if self.hdr_format:
                parts.append(self.hdr_format.upper())
            elif self.bit_depth:
                parts.append(f"{self.bit_depth}-bit")
            if self.bitrate:
                parts.append(f"{self.bitrate / 1_000_000:.2f} Mbps")
            if self.fps:
                parts.append(f"{self.fps:.3g} fps")
        elif self.track_type == TrackType.AUDIO:
            parts.append(self.language)
            if self.channels:
                parts.append(self.channel_layout or f"{self.channels}ch")
            if self.bitrate:
                parts.append(f"{self.bitrate / 1_000:.0f} kbps")
        else:
            parts.append(self.language)
            if self.subtitle_kind:
                parts.append(self.subtitle_kind.value)
        if self.name:
            parts.append(f'"{self.name}"')
        if self.language_inferred:
            parts.append("(inferred)")
        return " ".join(parts)


@dataclass(frozen=True)
class MediaInfo:
    """Normalized container and track metadata for an input MKV file."""

    path: Path
    source_slot: SourceSlot
    duration_seconds: float | None
    file_size_bytes: int
    container_bitrate: int | None
    tracks: list[TrackInfo]
    has_chapters: bool = False
    chapter_count: int = 0
    has_attachments: bool = False
    attachment_count: int = 0
    probed_by: str = "unknown"

    def tracks_of_type(self, track_type: TrackType) -> list[TrackInfo]:
        return [t for t in self.tracks if t.track_type == track_type]


@dataclass(frozen=True)
class TrackScore:
    """Explainable quality score with per-criterion breakdown."""

    total: float
    breakdown: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class PlannedTrack:
    """A track selected to be written into the merged output file."""

    track: TrackInfo
    score: TrackScore
    set_default: bool = False
    set_forced: bool = False
    reason: str = ""


def _normalize_language_tuple(langs: Iterable[str]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for item in langs:
        code = normalize_language(item)
        if code and code not in seen:
            seen.add(code)
            result.append(code)
    return tuple(result)


@dataclass
class MergeConfig:
    """Configuration controlling track selection, flags, and backend execution."""

    audio_languages: tuple[str, ...] = ("deu", "eng")
    subtitle_languages: tuple[str, ...] | None = None  # None -> mirror audio_languages
    backend: BackendChoice = "auto"
    keep_all_matching_audio: bool = False
    include_forced_subtitles: bool = True
    include_sdh_subtitles: bool = False
    include_commentary: bool = False
    prefer_hdr: bool = True
    infer_language_from_title: bool = True
    fallback_to_best_audio: bool = True
    default_subtitle_language: str | None = None
    keep_chapters: bool = True
    keep_attachments: bool = True
    max_duration_diff_seconds: float = 5.0
    on_duration_mismatch: DurationMismatchPolicy = "warn"
    overwrite: bool = False
    mkvmerge_path: str | Path | None = None
    ffmpeg_path: str | Path | None = None
    ffprobe_path: str | Path | None = None

    def __post_init__(self) -> None:
        self.audio_languages = _normalize_language_tuple(self.audio_languages)
        if self.subtitle_languages is not None:
            self.subtitle_languages = _normalize_language_tuple(self.subtitle_languages)
        if self.default_subtitle_language is not None:
            norm = normalize_language(self.default_subtitle_language)
            self.default_subtitle_language = None if norm == "und" else norm

    @property
    def effective_subtitle_languages(self) -> tuple[str, ...]:
        if self.subtitle_languages is None:
            return self.audio_languages
        return self.subtitle_languages


@dataclass(frozen=True)
class MergePlan:
    """Complete, inspectable plan describing how two MKV files will be merged."""

    backend: str
    media_a: MediaInfo
    media_b: MediaInfo
    video_track: PlannedTrack
    audio_tracks: list[PlannedTrack]
    subtitle_tracks: list[PlannedTrack]
    chapters_source: SourceSlot | None = None
    attachment_sources: list[SourceSlot] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        """Format a human-readable summary of the merge plan."""
        lines: list[str] = [
            f"Merge plan (backend: {self.backend})",
            f"  File A: {self.media_a.path}",
            f"  File B: {self.media_b.path}",
            "  Video:",
            (
                f"    - {self.video_track.track.describe()} "
                f"[score={self.video_track.score.total:.1f}, default={self.video_track.set_default}]"
            ),
            "  Audio:",
        ]
        for pt in self.audio_tracks:
            lines.append(
                f"    - {pt.track.describe()} "
                f"[score={pt.score.total:.1f}, default={pt.set_default}]"
            )
        if self.subtitle_tracks:
            lines.append("  Subtitles:")
            for pt in self.subtitle_tracks:
                lines.append(
                    f"    - {pt.track.describe()} "
                    f"[score={pt.score.total:.1f}, default={pt.set_default}, forced={pt.set_forced}]"
                )
        else:
            lines.append("  Subtitles: (none)")
        lines.append(
            f"  Chapters: {self.chapters_source.value if self.chapters_source else 'none'}"
        )
        att = ",".join(s.value for s in self.attachment_sources) if self.attachment_sources else "none"
        lines.append(f"  Attachments: {att}")
        if self.warnings:
            lines.append("  Warnings:")
            for w in self.warnings:
                lines.append(f"    ! {w}")
        return "\n".join(lines)


@dataclass(frozen=True)
class MergeResult:
    """Result returned after executing a merge."""

    output_path: Path
    backend: str
    plan: MergePlan
    command: list[str]
    duration_seconds: float
    output_size_bytes: int
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ToolPaths:
    """Resolved paths and version info for external CLI tools."""

    mkvmerge: Path | None = None
    ffmpeg: Path | None = None
    ffprobe: Path | None = None
    mkvmerge_version: str | None = None
    ffmpeg_version: str | None = None
    ffprobe_version: str | None = None


@dataclass(frozen=True)
class EnvironmentStatus:
    """Diagnostic summary of available external media tools."""

    os_name: str
    paths: ToolPaths
    recommended_backend: str | None
    mkvmerge_available: bool
    ffmpeg_available: bool
    ffprobe_available: bool
    install_hints: str
