"""End-to-end episode processing pipeline connecting all MaLoader tools."""

from __future__ import annotations

import logging
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from i18n import AppError, normalize_lang, t

from .config import (
    AppConfig,
    build_episode_output_path,
    get_language_profile,
    sanitize_filename,
)
from .downloader import download_stream
from .extractor_bridge import extract_streams_for_languages
from .merger_bridge import DownloadedVariant, merge_episode_variants, merge_manual_job
from .quality_probe import probe_episode as _probe_episode
from .quality_probe import probe_local_file as _probe_local_file
from .resolver import resolve_episode_sources, select_target_languages
from .terminal_ui import TerminalStatusDisplay, format_episode_label

logger = logging.getLogger(__name__)


class EpisodePipeline:
    """Orchestrates resolve -> extract -> download -> tag -> merge for each episode."""

    def __init__(
        self,
        config: AppConfig | None = None,
        *,
        terminal_display: TerminalStatusDisplay | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._config = config or AppConfig()
        self._terminal_display = terminal_display

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return self._config

    @property
    def terminal_display(self) -> TerminalStatusDisplay | None:
        with self._lock:
            return self._terminal_display

    def set_terminal_display(self, display: TerminalStatusDisplay | None) -> None:
        """Attach or detach the terminal status display in a thread-safe manner."""
        with self._lock:
            self._terminal_display = display

    def update_from_ui_settings(self, settings: dict[str, Any]) -> AppConfig:
        """Atomically apply UI settings so subsequent episodes use the new config."""
        with self._lock:
            self._config = self._config.with_ui_settings(settings)
            return self._config

    def merge_job(self, job: dict[str, Any]) -> dict[str, Any]:
        """Handle a manual merge request dispatched by the UI's MKV-Merger tab."""
        return merge_manual_job(job, self.config)

    def probe_episode(self, job: dict[str, Any]) -> dict[str, Any]:
        """Inspect real video/audio quality for an episode URL or local file."""
        if not isinstance(job, dict):
            raise ValueError("Expected a probe job object.")
        lang = normalize_lang(job.get("lang"))
        active_config = self.config
        if isinstance(job.get("settings"), dict):
            active_config = active_config.with_ui_settings(job["settings"])

        raw_path = str(job.get("path") or "").strip()
        raw_url = str(job.get("url") or "").strip()
        if raw_path:
            report = _probe_local_file(raw_path)
        elif raw_url:
            all_langs = bool(job.get("all_languages", True))
            report = _probe_episode(raw_url, active_config, all_languages=all_langs, lang=lang)
        else:
            from i18n import AppValueError

            raise AppValueError(
                "errors.probe.invalid_target",
                "Either 'url' or 'path' must be provided.",
            )
        return {"ok": True, **report.to_dict()}

    def process_episode(
        self,
        url: str,
        item: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Process a single queued episode URL strictly sequentially with live progress."""
        active_config = self.config
        if isinstance(item, dict) and isinstance(item.get("settings"), dict):
            active_config = active_config.with_ui_settings(item["settings"])

        lang = normalize_lang(item.get("lang") if isinstance(item, dict) else None)
        raw_reporter = item.get("report_progress") if isinstance(item, dict) else None

        display = self.terminal_display
        active_display = display if (display is not None and display.enabled) else None
        ep_label = format_episode_label(url, item)
        q_index = item.get("queue_index") if isinstance(item, dict) else None
        q_total = item.get("queue_total") if isinstance(item, dict) else None

        if active_display is not None:
            active_display.begin_episode(
                ep_label,
                index=q_index if isinstance(q_index, int) and not isinstance(q_index, bool) else None,
                total=q_total if isinstance(q_total, int) and not isinstance(q_total, bool) else None,
            )

        def _report(
            progress: float | None = None,
            message: str | None = None,
            *,
            stage: str | None = None,
        ) -> None:
            if callable(raw_reporter):
                try:
                    raw_reporter(progress, message, stage=stage)
                except Exception:
                    pass
            if active_display is not None:
                try:
                    active_display.update(progress, message, stage=stage)
                except Exception:
                    pass

        finished = False

        def _finish(result: dict[str, Any]) -> dict[str, Any]:
            nonlocal finished
            if not finished and active_display is not None:
                finished = True
                ok = bool(result.get("ok"))
                summary = str(result.get("message") or result.get("error") or "")
                try:
                    active_display.finish_episode(ok=ok, summary=summary, label=ep_label)
                except Exception:
                    pass
            return result

        try:
            return _finish(self._run_episode(url, item, active_config, lang, _report))
        except BaseException:
            if not finished and active_display is not None:
                finished = True
                try:
                    active_display.clear_line()
                except Exception:
                    pass
            raise

    def _run_episode(
        self,
        url: str,
        item: dict[str, Any] | None,
        active_config: AppConfig,
        lang: str,
        _report: Any,
    ) -> dict[str, Any]:
        final_path = build_episode_output_path(item, active_config)
        if final_path.exists() and not active_config.overwrite:
            skip_msg = t("pipeline.msg.skipped_exists", lang=lang, filename=final_path.name)
            _report(100.0, skip_msg, stage=t("pipeline.stage.done", lang=lang))
            return {
                "ok": True,
                "message": skip_msg,
                "output_path": str(final_path),
            }

        temp_root = Path(active_config.temp_dir)
        temp_root.mkdir(parents=True, exist_ok=True)
        ep_temp_dir = Path(tempfile.mkdtemp(prefix="ep_", dir=str(temp_root)))

        stage_resolve = t("pipeline.stage.resolve", lang=lang)
        stage_extract = t("pipeline.stage.extract", lang=lang)
        stage_download = t("pipeline.stage.download", lang=lang)
        stage_merge = t("pipeline.stage.merge", lang=lang)
        stage_finalize = t("pipeline.stage.finalize", lang=lang)

        try:
            # [1/4] Resolve AniWorld episode page into per-language hoster candidates
            _report(0.0, t("pipeline.msg.loading_episode", lang=lang), stage=stage_resolve)
            sources = resolve_episode_sources(url, active_config)
            target_languages = select_target_languages(sources.by_language, active_config)
            if not target_languages:
                return {
                    "ok": False,
                    "error_code": "pipeline.msg.no_matching_sources",
                    "error_params": {},
                    "error": t("pipeline.msg.no_matching_sources", lang=lang),
                }
            _report(
                5.0,
                t("pipeline.msg.sources_found", lang=lang, count=len(target_languages)),
                stage=stage_resolve,
            )

            # [2/4] Sniff actual stream manifest URLs via tools.extractor.StreamDetector
            def _on_extract_progress(completed: int, total: int, msg: str) -> None:
                frac = (completed / total) if total > 0 else 0.0
                _report(5.0 + frac * 10.0, msg, stage=stage_extract)

            extraction = extract_streams_for_languages(
                target_languages,
                sources.by_language,
                active_config,
                lang=lang,
                progress_callback=_on_extract_progress,
            )
            if not extraction.streams:
                detail = (
                    "; ".join(extraction.errors)
                    if extraction.errors
                    else t("pipeline.msg.unknown_reason", lang=lang)
                )
                return {
                    "ok": False,
                    "error_code": "pipeline.msg.no_stream_found",
                    "error_params": {"detail": detail},
                    "error": t("pipeline.msg.no_stream_found", lang=lang, detail=detail),
                }

            # [3/4] Download each extracted language variant and tag with ISO metadata
            item_langs = item.get("languages") if isinstance(item, dict) else None
            downloaded_variants: list[DownloadedVariant] = []
            dl_errors: list[str] = []
            stream_count = len(extraction.streams)
            dl_start = 15.0
            dl_end = 90.0 if stream_count > 1 else 98.0
            slice_width = (dl_end - dl_start) / stream_count

            for idx, extracted in enumerate(extraction.streams):
                profile_code = extracted.lang_code
                if (
                    sources.used_direct_fallback
                    and profile_code == "default"
                    and isinstance(item_langs, list)
                    and len(item_langs) == 1
                ):
                    profile_code = str(item_langs[0])

                profile = get_language_profile(profile_code)
                safe_lang = sanitize_filename(profile.code) or "default"
                variant_path = ep_temp_dir / f"{safe_lang}.mkv"

                slice_start = dl_start + idx * slice_width
                _report(
                    slice_start,
                    t(
                        "pipeline.msg.starting_download",
                        lang=lang,
                        label=profile.label,
                        hoster=extracted.hoster,
                    ),
                    stage=stage_download,
                )

                def _make_dl_cb(
                    start_pct: float,
                    width: float,
                    label: str,
                    hoster: str,
                ) -> Any:
                    def _on_dl_progress(pct: float, detail: str) -> None:
                        clamped = max(0.0, min(100.0, float(pct)))
                        overall = start_pct + (clamped / 100.0) * width
                        msg = (
                            t(
                                "pipeline.msg.download_detail",
                                lang=lang,
                                label=label,
                                hoster=hoster,
                                detail=detail,
                            )
                            if detail
                            else t(
                                "pipeline.msg.download_label",
                                lang=lang,
                                label=label,
                                hoster=hoster,
                            )
                        )
                        _report(overall, msg, stage=stage_download)

                    return _on_dl_progress

                dl_cb = _make_dl_cb(slice_start, slice_width, profile.label, extracted.hoster)

                candidates = list(extracted.all_streams) or [extracted.stream_url]
                saved_path: Path | None = None
                last_err: Exception | None = None
                for candidate_url in candidates:
                    try:
                        saved_path = download_stream(
                            candidate_url,
                            variant_path,
                            referer=extracted.page_url,
                            audio_language=profile.audio_iso if profile.audio_iso != "und" else None,
                            audio_title=profile.audio_title,
                            subtitle_language=profile.subtitle_iso,
                            config=active_config,
                            lang=lang,
                            progress_callback=dl_cb,
                        )
                        break
                    except Exception as exc:
                        last_err = exc

                if saved_path is not None:
                    downloaded_variants.append(
                        DownloadedVariant(
                            lang_code=profile.code,
                            label=profile.label,
                            audio_iso=profile.audio_iso,
                            subtitle_iso=profile.subtitle_iso,
                            path=saved_path,
                        )
                    )
                else:
                    if isinstance(last_err, AppError):
                        err_text = last_err.localize(lang)
                    else:
                        err_text = str(last_err)
                    dl_errors.append(f"{profile.label}: {err_text}")

            if not downloaded_variants:
                detail = (
                    "; ".join(dl_errors)
                    if dl_errors
                    else t("pipeline.msg.unknown_download_error", lang=lang)
                )
                return {
                    "ok": False,
                    "error_code": "pipeline.msg.download_failed",
                    "error_params": {"detail": detail},
                    "error": t("pipeline.msg.download_failed", lang=lang, detail=detail),
                }

            # [4/4] Finalize single variant or merge multiple variants with MkvMerger
            if len(downloaded_variants) > 1:
                _report(90.0, t("pipeline.msg.merging_tracks", lang=lang), stage=stage_merge)

                def _on_merge_progress(pct: float, detail: str) -> None:
                    clamped = max(0.0, min(100.0, float(pct)))
                    _report(90.0 + (clamped / 100.0) * 9.0, detail, stage=stage_merge)

                merge_cb = _on_merge_progress
            else:
                _report(98.0, t("pipeline.msg.saving_mkv", lang=lang), stage=stage_finalize)
                merge_cb = None

            summary = merge_episode_variants(
                downloaded_variants,
                final_path,
                active_config,
                temp_dir=ep_temp_dir,
                lang=lang,
                progress_callback=merge_cb,
            )

            lang_labels = ", ".join(v.label for v in downloaded_variants)
            if summary.merged:
                message = t(
                    "pipeline.msg.finished_merged",
                    lang=lang,
                    languages=lang_labels,
                    backend=summary.backend,
                    filename=summary.output_path.name,
                )
            else:
                message = t(
                    "pipeline.msg.finished_single",
                    lang=lang,
                    languages=lang_labels,
                    filename=summary.output_path.name,
                )

            return {
                "ok": True,
                "message": message,
                "output_path": str(summary.output_path),
                "warnings": list(summary.warnings),
            }
        except AppError as exc:
            logger.warning("Episode processing failed (%s): %s", exc.code, exc.message)
            return {
                "ok": False,
                "error_code": exc.code,
                "error_params": exc.params,
                "error": exc.localize(lang),
            }
        except Exception:
            logger.exception("Unexpected error while processing episode URL: %s", url)
            return {
                "ok": False,
                "error_code": "errors.unexpected",
                "error_params": {},
                "error": t("errors.unexpected", lang=lang),
            }
        finally:
            if not active_config.keep_temp_files and ep_temp_dir.exists():
                shutil.rmtree(ep_temp_dir, ignore_errors=True)
