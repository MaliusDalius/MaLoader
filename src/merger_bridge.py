"""Bridge between MaLoader orchestration and tools.merger.mkv_merger."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from i18n import AppError, AppValueError, normalize_lang, t
from tools.merger.mkv_merger import (
    MergeConfig,
    MkvMerger,
    TrackType,
    normalize_language,
)
from tools.merger.mkv_merger.tools import resolve_backend

from .config import PROJECT_ROOT, AppConfig
from .downloader import remux_and_tag_mkv

MergeProgressCallback = Callable[[float, str], None]


@dataclass(frozen=True)
class DownloadedVariant:
    """A downloaded single-language MKV file ready to finalize or merge."""

    lang_code: str
    label: str
    audio_iso: str
    subtitle_iso: str | None
    path: Path


@dataclass(frozen=True)
class MergeSummary:
    """Result returned after finalizing or merging episode variants."""

    output_path: Path
    merged: bool
    backend: str
    languages: tuple[str, ...]
    warnings: tuple[str, ...] = ()


def _dedupe(items: list[str]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return tuple(result)


def merge_episode_variants(
    variants: list[DownloadedVariant],
    final_output_path: Path,
    config: AppConfig,
    *,
    temp_dir: Path | None = None,
    lang: str = "en",
    progress_callback: MergeProgressCallback | None = None,
) -> MergeSummary:
    """Move a single variant or losslessly merge 2+ variants into ``final_output_path``."""
    if not variants:
        raise AppValueError(
            "errors.merger.no_variants",
            "No downloaded variants available to merge.",
        )

    final_path = Path(final_output_path)
    final_path.parent.mkdir(parents=True, exist_ok=True)
    ordered_langs = tuple(v.lang_code for v in variants)

    if len(variants) == 1:
        source_path = Path(variants[0].path)
        if source_path.resolve() != final_path.resolve():
            if final_path.exists() and config.overwrite:
                final_path.unlink()
            shutil.move(str(source_path), str(final_path))
        if progress_callback is not None:
            progress_callback(100.0, t("merger.finalized", lang=lang))
        return MergeSummary(
            output_path=final_path,
            merged=False,
            backend="direct",
            languages=ordered_langs,
            warnings=(),
        )

    audio_langs = _dedupe([v.audio_iso for v in variants if v.audio_iso and v.audio_iso != "und"])
    if not audio_langs:
        audio_langs = ("*",)

    sub_langs = _dedupe([v.subtitle_iso for v in variants if v.subtitle_iso])
    if not sub_langs:
        sub_langs = ("*",)

    merge_cfg = MergeConfig(
        audio_languages=audio_langs,
        subtitle_languages=sub_langs,
        backend=config.merger_backend,
        keep_all_matching_audio=not config.deduplicate_audio_languages,
        overwrite=True,
        on_duration_mismatch="warn",
    )
    merger = MkvMerger(merge_cfg)

    work_dir = Path(temp_dir) if temp_dir is not None else final_path.parent
    work_dir.mkdir(parents=True, exist_ok=True)

    current_path = Path(variants[0].path)
    active_backend = config.merger_backend
    warnings: list[str] = []
    intermediate_files: list[Path] = []
    total_steps = len(variants) - 1

    try:
        for idx, next_variant in enumerate(variants[1:], start=1):
            is_last = idx == total_steps
            step_output = final_path if is_last else (work_dir / f"merge_step_{idx}.mkv")

            step_cb: Callable[[float], None] | None = None
            if progress_callback is not None:

                def _make_step_cb(step_index: int) -> Callable[[float], None]:
                    def _on_step(pct: float) -> None:
                        clamped = max(0.0, min(100.0, float(pct)))
                        overall = ((step_index - 1) + clamped / 100.0) / total_steps * 100.0
                        progress_callback(
                            overall,
                            t(
                                "merger.step_progress",
                                lang=lang,
                                step=step_index,
                                total=total_steps,
                                percent=f"{clamped:.0f}",
                            ),
                        )

                    return _on_step

                step_cb = _make_step_cb(idx)

            result = merger.merge(
                current_path,
                next_variant.path,
                step_output,
                progress_callback=step_cb,
            )
            active_backend = result.backend
            warnings.extend(result.warnings)

            if current_path in intermediate_files and not config.keep_temp_files:
                current_path.unlink(missing_ok=True)
            if not is_last:
                intermediate_files.append(step_output)
            current_path = step_output
    finally:
        if not config.keep_temp_files:
            for tmp_file in intermediate_files:
                if tmp_file.exists() and tmp_file.resolve() != final_path.resolve():
                    tmp_file.unlink(missing_ok=True)

    return MergeSummary(
        output_path=final_path,
        merged=True,
        backend=active_backend,
        languages=ordered_langs,
        warnings=tuple(warnings),
    )


def _resolve_existing_input(raw_path: str) -> Path:
    text = str(raw_path or "").strip()
    if not text:
        raise AppValueError(
            "errors.merger.empty_input_path",
            "Input path must not be empty.",
        )
    candidate = Path(text)
    if candidate.is_absolute():
        if candidate.is_file():
            return candidate.resolve()
        raise AppValueError(
            "errors.merger.input_not_found",
            f"Input file not found: {text}",
            {"path": text},
        )
    if candidate.is_file():
        return candidate.resolve()
    root_candidate = (PROJECT_ROOT / candidate).resolve()
    if root_candidate.is_file():
        return root_candidate
    raise AppValueError(
        "errors.merger.input_not_found",
        f"Input file not found: {text}",
        {"path": text},
    )


def _resolve_output_path(raw_path: str) -> Path:
    text = str(raw_path or "").strip()
    if not text:
        raise AppValueError(
            "errors.merger.empty_output_path",
            "Output path must not be empty.",
        )
    candidate = Path(text)
    if candidate.is_absolute():
        return candidate
    return (PROJECT_ROOT / candidate).resolve()


def _format_subprocess_error(proc: subprocess.CompletedProcess[str]) -> str:
    raw = (proc.stderr or proc.stdout or "").strip()
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    return lines[-1] if lines else "Unknown error"


def _mux_mixed_tracks(
    entries: list[dict[str, Any]],
    output_path: Path,
    *,
    backend_name: str,
    tool_paths: Any,
) -> list[str]:
    """Losslessly mux a single file or mixed video/audio/subtitle inputs into MKV."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.parent / f".{output_path.stem}.mux.{os.getpid()}.mkv"
    warnings: list[str] = []

    if backend_name == "mkvmerge":
        if tool_paths.mkvmerge is None:
            raise AppError(
                "errors.merger.mkvmerge_missing",
                "mkvmerge is not available.",
                http_status=500,
                error_type="merge_error",
            )
        cmd: list[str] = [str(tool_paths.mkvmerge), "-o", str(tmp_path)]
        for entry in entries:
            media = entry["media"]
            lang = entry["language"]
            title = entry["title"]
            is_default = bool(entry["default"])
            track_ids = [t.track_id for t in media.tracks if not t.attached_pic]
            if not track_ids:
                track_ids = [0]
            for tid in track_ids:
                if lang and lang != "und":
                    cmd.extend(["--language", f"{tid}:{lang}"])
                if title:
                    cmd.extend(["--track-name", f"{tid}:{title}"])
                cmd.extend(["--default-track-flag", f"{tid}:{'yes' if is_default else 'no'}"])
            cmd.append(str(entry["path"]))

        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if completed.returncode not in (0, 1):
            tmp_path.unlink(missing_ok=True)
            detail = _format_subprocess_error(completed)
            raise AppError(
                "errors.merger.mkvmerge_failed",
                f"mkvmerge failed (exit code {completed.returncode}): {detail}",
                {"code": completed.returncode, "detail": detail},
                http_status=500,
                error_type="merge_error",
            )
        if completed.returncode == 1 and completed.stdout:
            for line in completed.stdout.splitlines():
                if "warning" in line.lower():
                    warnings.append(line.strip())
    elif backend_name == "ffmpeg":
        if tool_paths.ffmpeg is None:
            raise AppError(
                "errors.merger.ffmpeg_missing",
                "FFmpeg is not available.",
                http_status=500,
                error_type="merge_error",
            )
        cmd = [str(tool_paths.ffmpeg), "-hide_banner", "-loglevel", "error", "-y"]
        for entry in entries:
            cmd.extend(["-i", str(entry["path"])])
        for idx in range(len(entries)):
            cmd.extend(["-map", str(idx)])
        cmd.extend(["-c", "copy"])

        audio_idx = 0
        sub_idx = 0
        for entry in entries:
            media = entry["media"]
            lang = entry["language"]
            title = entry["title"]
            is_default = bool(entry["default"])
            for track in media.tracks:
                if track.attached_pic:
                    continue
                if track.track_type == TrackType.AUDIO:
                    if lang and lang != "und":
                        cmd.extend([f"-metadata:s:a:{audio_idx}", f"language={lang}"])
                    if title:
                        cmd.extend([f"-metadata:s:a:{audio_idx}", f"title={title}"])
                    cmd.extend([f"-disposition:a:{audio_idx}", "default" if is_default else "0"])
                    audio_idx += 1
                elif track.track_type == TrackType.SUBTITLE:
                    if lang and lang != "und":
                        cmd.extend([f"-metadata:s:s:{sub_idx}", f"language={lang}"])
                    if title:
                        cmd.extend([f"-metadata:s:s:{sub_idx}", f"title={title}"])
                    cmd.extend([f"-disposition:s:s:{sub_idx}", "default" if is_default else "0"])
                    sub_idx += 1

        cmd.extend(["-f", "matroska", str(tmp_path)])
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if completed.returncode != 0:
            tmp_path.unlink(missing_ok=True)
            detail = _format_subprocess_error(completed)
            raise AppError(
                "errors.merger.ffmpeg_failed",
                f"FFmpeg muxing failed (exit code {completed.returncode}): {detail}",
                {"code": completed.returncode, "detail": detail},
                http_status=500,
                error_type="merge_error",
            )
    else:
        raise AppError(
            "errors.merger.unsupported_backend",
            f"Unsupported merger backend: {backend_name}",
            {"backend": backend_name},
            http_status=500,
            error_type="merge_error",
        )

    os.replace(tmp_path, output_path)
    return warnings


def merge_manual_job(
    job: dict[str, Any],
    config: AppConfig | None = None,
) -> dict[str, Any]:
    """Execute a manual merge job dispatched by the UI's MKV-Merger tab."""
    if not isinstance(job, dict):
        raise AppValueError(
            "errors.merger.invalid_job",
            "Expected a merge job object.",
        )

    ui_lang = normalize_lang(job.get("lang"))
    effective_cfg = (config or AppConfig()).with_ui_settings(job.get("settings"))
    if job.get("backend"):
        effective_cfg.merger_backend = str(job["backend"]).strip().lower()  # type: ignore[assignment]
    overwrite = bool(job.get("overwrite", effective_cfg.overwrite))
    effective_cfg.overwrite = overwrite
    delete_sources = bool(job.get("delete_sources", False))

    output_path = _resolve_output_path(str(job.get("output_path") or ""))
    if output_path.exists() and not overwrite:
        raise AppValueError(
            "errors.merger.output_exists",
            f"Output file already exists: {output_path}",
            {"path": str(output_path)},
        )

    raw_inputs = job.get("inputs")
    if not isinstance(raw_inputs, list) or not raw_inputs:
        raise AppValueError(
            "errors.merger.no_inputs",
            "At least one input file is required.",
        )

    # Stably move entries marked default=True to the front so primary tracks win ordering.
    sorted_inputs = sorted(
        enumerate(raw_inputs),
        key=lambda pair: (0 if bool(pair[1].get("default", False)) else 1, pair[0]),
    )

    merge_cfg = MergeConfig(backend=effective_cfg.merger_backend)
    backend_name, tool_paths = resolve_backend(merge_cfg)
    merger = MkvMerger(merge_cfg)

    resolved_entries: list[dict[str, Any]] = []
    source_paths: list[Path] = []
    for _orig_idx, raw_entry in sorted_inputs:
        in_path = _resolve_existing_input(str(raw_entry.get("path") or ""))
        media = merger.inspect(in_path)
        norm_lang = normalize_language(str(raw_entry.get("language") or "und"))
        title = str(raw_entry.get("title") or "").strip()
        is_default = bool(raw_entry.get("default", False))
        has_video = any(
            t.track_type == TrackType.VIDEO and not t.attached_pic for t in media.tracks
        )
        resolved_entries.append(
            {
                "path": in_path,
                "media": media,
                "language": norm_lang,
                "title": title,
                "default": is_default,
                "has_video": has_video,
            }
        )
        source_paths.append(in_path)

    temp_root = Path(effective_cfg.temp_dir)
    temp_root.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="merge_", dir=str(temp_root)))

    used_backend = backend_name
    warnings: list[str] = []

    try:
        all_have_video = all(entry["has_video"] for entry in resolved_entries)
        if len(resolved_entries) >= 2 and all_have_video:
            variants: list[DownloadedVariant] = []
            for idx, entry in enumerate(resolved_entries):
                src_path = entry["path"]
                lang = entry["language"]
                title = entry["title"]
                variant_path = src_path

                needs_tag = (
                    tool_paths.ffmpeg is not None
                    and (lang != "und" or bool(title) or src_path.suffix.lower() != ".mkv")
                )
                if needs_tag:
                    tagged_path = work_dir / f"in_{idx}.mkv"
                    variant_path = remux_and_tag_mkv(
                        src_path,
                        tagged_path,
                        ffmpeg_path=tool_paths.ffmpeg,
                        audio_language=lang if lang != "und" else None,
                        audio_title=title or None,
                        subtitle_language=None,
                    )

                variants.append(
                    DownloadedVariant(
                        lang_code=lang,
                        label=title or lang,
                        audio_iso=lang,
                        subtitle_iso=None,
                        path=variant_path,
                    )
                )

            summary = merge_episode_variants(
                variants,
                output_path,
                effective_cfg,
                temp_dir=work_dir,
                lang=ui_lang,
            )
            used_backend = summary.backend
            warnings = list(summary.warnings)
        else:
            warnings = _mux_mixed_tracks(
                resolved_entries,
                output_path,
                backend_name=backend_name,
                tool_paths=tool_paths,
            )

        if delete_sources and output_path.is_file():
            out_resolved = output_path.resolve()
            for src_path in source_paths:
                if src_path.exists() and src_path.resolve() != out_resolved:
                    src_path.unlink(missing_ok=True)
    finally:
        if not effective_cfg.keep_temp_files and work_dir.exists():
            shutil.rmtree(work_dir, ignore_errors=True)

    msg_params = {"backend": used_backend, "filename": output_path.name}
    return {
        "ok": True,
        "output_path": str(output_path),
        "backend": used_backend,
        "input_count": len(resolved_entries),
        "warnings": warnings,
        "message_key": "merger.created",
        "message_params": msg_params,
        "message": t("merger.created", lang=ui_lang, **msg_params),
    }
