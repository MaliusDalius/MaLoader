"""Merge planning: select highest-quality tracks for requested languages."""

from __future__ import annotations

from .exceptions import NoMatchingTracksError, ValidationError
from .models import (
    MediaInfo,
    MergeConfig,
    MergePlan,
    PlannedTrack,
    SourceSlot,
    SubtitleKind,
    TrackInfo,
    TrackScore,
    TrackType,
)
from .scoring import score_audio, score_subtitle, score_video


def _ordered_unique_languages(
    requested: tuple[str, ...],
    candidates: list[TrackInfo],
) -> list[str]:
    """Expand wildcard '*' to all present languages while preserving requested priority."""
    ordered: list[str] = []
    seen: set[str] = set()
    for lang in requested:
        if lang == "*":
            present = sorted({t.language for t in candidates})
            for p in present:
                if p not in seen:
                    seen.add(p)
                    ordered.append(p)
        elif lang not in seen:
            seen.add(lang)
            ordered.append(lang)
    return ordered


def _select_best_video(
    media_a: MediaInfo,
    media_b: MediaInfo,
    config: MergeConfig,
) -> PlannedTrack:
    videos_a = [t for t in media_a.tracks_of_type(TrackType.VIDEO) if not t.attached_pic]
    videos_b = [t for t in media_b.tracks_of_type(TrackType.VIDEO) if not t.attached_pic]

    if not videos_a:
        raise ValidationError(f"File A has no video track: {media_a.path}")
    if not videos_b:
        raise ValidationError(f"File B has no video track: {media_b.path}")

    scored: list[tuple[TrackInfo, TrackScore]] = [
        (t, score_video(t, prefer_hdr=config.prefer_hdr)) for t in (*videos_a, *videos_b)
    ]
    # Deterministic tie-breaking: higher score, then File A over File B, then lower track_id
    scored.sort(
        key=lambda item: (
            -item[1].total,
            0 if item[0].source_slot == SourceSlot.FILE_A else 1,
            item[0].track_id,
        )
    )
    best_track, best_score = scored[0]
    return PlannedTrack(
        track=best_track,
        score=best_score,
        set_default=True,
        set_forced=False,
        reason="highest video quality score",
    )


def _select_audio_tracks(
    media_a: MediaInfo,
    media_b: MediaInfo,
    config: MergeConfig,
    warnings: list[str],
) -> list[PlannedTrack]:
    all_audio = [
        *media_a.tracks_of_type(TrackType.AUDIO),
        *media_b.tracks_of_type(TrackType.AUDIO),
    ]
    if not all_audio:
        raise ValidationError("Neither input file contains any audio track.")

    eligible = [
        t
        for t in all_audio
        if config.include_commentary or (not t.commentary and not t.visual_impaired)
    ]
    if not eligible:
        eligible = all_audio
        warnings.append(
            "All audio tracks were marked commentary/visual-impaired; falling back to all tracks."
        )

    scored_map: dict[tuple[SourceSlot, int], TrackScore] = {
        (t.source_slot, t.track_id): score_audio(t) for t in eligible
    }

    target_langs = _ordered_unique_languages(config.audio_languages, eligible)
    selected: list[tuple[TrackInfo, TrackScore, str]] = []
    used_keys: set[tuple[SourceSlot, int]] = set()

    for lang in target_langs:
        matches = [t for t in eligible if t.language == lang]
        if not matches:
            continue
        matches.sort(
            key=lambda t: (
                -scored_map[(t.source_slot, t.track_id)].total,
                0 if t.source_slot == SourceSlot.FILE_A else 1,
                t.track_id,
            )
        )
        chosen = matches if config.keep_all_matching_audio else matches[:1]
        for t in chosen:
            key = (t.source_slot, t.track_id)
            if key not in used_keys:
                used_keys.add(key)
                selected.append(
                    (
                        t,
                        scored_map[key],
                        f"best audio for language '{lang}'"
                        if not config.keep_all_matching_audio
                        else f"matching audio for language '{lang}'",
                    )
                )

    if not selected:
        if not config.fallback_to_best_audio:
            raise NoMatchingTracksError(
                f"No audio track matched requested languages: {', '.join(config.audio_languages)}"
            )
        eligible.sort(
            key=lambda t: (
                -scored_map[(t.source_slot, t.track_id)].total,
                0 if t.source_slot == SourceSlot.FILE_A else 1,
                t.track_id,
            )
        )
        best = eligible[0]
        selected.append(
            (
                best,
                scored_map[(best.source_slot, best.track_id)],
                "fallback to highest-scoring audio (no requested language matched)",
            )
        )
        warnings.append(
            f"No audio matched requested languages ({', '.join(config.audio_languages)}); "
            f"fell back to {best.describe()}."
        )

    planned: list[PlannedTrack] = []
    for idx, (track, score, reason) in enumerate(selected):
        planned.append(
            PlannedTrack(
                track=track,
                score=score,
                set_default=(idx == 0),
                set_forced=False,
                reason=reason,
            )
        )
    return planned


def _select_subtitle_tracks(
    media_a: MediaInfo,
    media_b: MediaInfo,
    config: MergeConfig,
    audio_tracks: list[PlannedTrack],
) -> list[PlannedTrack]:
    sub_langs = config.effective_subtitle_languages
    if not sub_langs:
        return []

    all_subs = [
        *media_a.tracks_of_type(TrackType.SUBTITLE),
        *media_b.tracks_of_type(TrackType.SUBTITLE),
    ]
    if not all_subs:
        return []

    eligible = [
        t for t in all_subs if config.include_commentary or not t.commentary
    ]
    if not eligible:
        return []

    scored_map: dict[tuple[SourceSlot, int], TrackScore] = {
        (t.source_slot, t.track_id): score_subtitle(t) for t in eligible
    }

    def _sort_subs(items: list[TrackInfo]) -> list[TrackInfo]:
        return sorted(
            items,
            key=lambda t: (
                -scored_map[(t.source_slot, t.track_id)].total,
                0 if t.source_slot == SourceSlot.FILE_A else 1,
                t.track_id,
            ),
        )

    target_langs = _ordered_unique_languages(sub_langs, eligible)
    chosen: list[tuple[TrackInfo, TrackScore, bool, str]] = []
    used_keys: set[tuple[SourceSlot, int]] = set()

    def _add(track: TrackInfo, is_forced: bool, reason: str) -> None:
        key = (track.source_slot, track.track_id)
        if key in used_keys:
            return
        used_keys.add(key)
        chosen.append((track, scored_map[key], is_forced, reason))

    for lang in target_langs:
        lang_subs = [t for t in eligible if t.language == lang]
        if not lang_subs:
            continue

        forced_subs = _sort_subs([t for t in lang_subs if t.subtitle_kind == SubtitleKind.FORCED])
        full_subs = _sort_subs([t for t in lang_subs if t.subtitle_kind == SubtitleKind.FULL])
        sdh_subs = _sort_subs([t for t in lang_subs if t.subtitle_kind == SubtitleKind.SDH])
        commentary_subs = _sort_subs(
            [t for t in lang_subs if t.subtitle_kind == SubtitleKind.COMMENTARY]
        )

        # Forced subtitle first so players find it cleanly
        if config.include_forced_subtitles and forced_subs:
            _add(forced_subs[0], True, f"best forced subtitle for '{lang}'")

        # Regular full subtitle, falling back to SDH if no regular full exists
        if full_subs:
            _add(full_subs[0], False, f"best full subtitle for '{lang}'")
        elif sdh_subs:
            _add(sdh_subs[0], False, f"SDH subtitle fallback for '{lang}'")

        # Optional extra SDH subtitle even if a regular full subtitle was included
        if config.include_sdh_subtitles and sdh_subs:
            _add(sdh_subs[0], False, f"SDH subtitle for '{lang}'")

        # Optional commentary subtitles
        if config.include_commentary and commentary_subs:
            _add(commentary_subs[0], False, f"commentary subtitle for '{lang}'")

    if not chosen:
        return []

    # Determine which subtitle (if any) gets default=True
    default_index: int | None = None
    primary_audio_lang = audio_tracks[0].track.language if audio_tracks else None

    if config.default_subtitle_language:
        # Prefer forced for default_subtitle_language if present, else first match
        for idx, (t, _, is_forced, _) in enumerate(chosen):
            if t.language == config.default_subtitle_language and is_forced:
                default_index = idx
                break
        if default_index is None:
            for idx, (t, _, _, _) in enumerate(chosen):
                if t.language == config.default_subtitle_language:
                    default_index = idx
                    break
    elif primary_audio_lang:
        # Standard home-theater convention: default forced subtitle for primary audio language
        for idx, (t, _, is_forced, _) in enumerate(chosen):
            if t.language == primary_audio_lang and is_forced:
                default_index = idx
                break

    planned: list[PlannedTrack] = []
    for idx, (track, score, is_forced, reason) in enumerate(chosen):
        planned.append(
            PlannedTrack(
                track=track,
                score=score,
                set_default=(idx == default_index),
                set_forced=is_forced,
                reason=reason,
            )
        )
    return planned


def build_merge_plan(
    media_a: MediaInfo,
    media_b: MediaInfo,
    config: MergeConfig,
    backend: str,
) -> MergePlan:
    """Create an inspectable, deterministic MergePlan from two probed MKV files."""
    warnings: list[str] = []

    duration_mismatch = False
    if (
        media_a.duration_seconds is not None
        and media_b.duration_seconds is not None
    ):
        diff = abs(media_a.duration_seconds - media_b.duration_seconds)
        if diff > config.max_duration_diff_seconds:
            duration_mismatch = True
            msg = (
                f"Duration mismatch: File A is {media_a.duration_seconds:.2f}s, "
                f"File B is {media_b.duration_seconds:.2f}s (diff={diff:.2f}s > "
                f"limit={config.max_duration_diff_seconds:.2f}s)."
            )
            if config.on_duration_mismatch == "error":
                raise ValidationError(msg)
            if config.on_duration_mismatch == "warn":
                warnings.append(msg)

    video_track = _select_best_video(media_a, media_b, config)
    audio_tracks = _select_audio_tracks(media_a, media_b, config, warnings)
    subtitle_tracks = _select_subtitle_tracks(media_a, media_b, config, audio_tracks)

    media_by_slot = {
        SourceSlot.FILE_A: media_a,
        SourceSlot.FILE_B: media_b,
    }
    video_slot = video_track.track.source_slot
    other_slot = SourceSlot.FILE_B if video_slot == SourceSlot.FILE_A else SourceSlot.FILE_A

    # Chapters: prefer winning video source if it has chapters, else the other source
    chapters_source: SourceSlot | None = None
    if config.keep_chapters:
        if media_by_slot[video_slot].has_chapters:
            chapters_source = video_slot
        elif media_by_slot[other_slot].has_chapters and not duration_mismatch:
            chapters_source = other_slot

    # Attachments: include sources that supplied ASS/SSA subtitles; else winning video source
    attachment_sources: list[SourceSlot] = []
    if config.keep_attachments:
        ass_slots: list[SourceSlot] = []
        for pt in subtitle_tracks:
            if (
                pt.track.is_ass_subtitle
                and media_by_slot[pt.track.source_slot].has_attachments
                and pt.track.source_slot not in ass_slots
            ):
                ass_slots.append(pt.track.source_slot)
        if ass_slots:
            attachment_sources = ass_slots
        elif media_by_slot[video_slot].has_attachments:
            attachment_sources = [video_slot]

    return MergePlan(
        backend=backend,
        media_a=media_a,
        media_b=media_b,
        video_track=video_track,
        audio_tracks=audio_tracks,
        subtitle_tracks=subtitle_tracks,
        chapters_source=chapters_source,
        attachment_sources=attachment_sources,
        warnings=warnings,
    )
