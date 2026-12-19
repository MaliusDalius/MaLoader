"""End-to-end episode processing pipeline connecting all MaLoader tools."""

from __future__ import annotations

import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from .config import (
    AppConfig,
    build_episode_output_path,
    get_language_profile,
    sanitize_filename,
)
from .downloader import download_stream
from .extractor_bridge import extract_streams_for_languages
from .merger_bridge import DownloadedVariant, merge_episode_variants, merge_manual_job
from .resolver import resolve_episode_sources, select_target_languages


class EpisodePipeline:
    """Orchestrates resolve -> extract -> download -> tag -> merge for each episode."""

    def __init__(self, config: AppConfig | None = None) -> None:
        self._lock = threading.RLock()
        self._config = config or AppConfig()

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return self._config

    def update_from_ui_settings(self, settings: dict[str, Any]) -> AppConfig:
        """Atomically apply UI settings so subsequent episodes use the new config."""
        with self._lock:
            self._config = self._config.with_ui_settings(settings)
            return self._config

    def merge_job(self, job: dict[str, Any]) -> dict[str, Any]:
        """Handle a manual merge request dispatched by the UI's MKV-Merger tab."""
        return merge_manual_job(job, self.config)

    def process_episode(
        self,
        url: str,
        item: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Process a single queued episode URL strictly sequentially with live progress."""
        active_config = self.config
        if isinstance(item, dict) and isinstance(item.get("settings"), dict):
            active_config = active_config.with_ui_settings(item["settings"])

        raw_reporter = item.get("report_progress") if isinstance(item, dict) else None

        def _report(
            progress: float | None = None,
            message: str | None = None,
            *,
            stage: str | None = None,
        ) -> None:
            if not callable(raw_reporter):
                return
            try:
                raw_reporter(progress, message, stage=stage)
            except Exception:
                pass

        final_path = build_episode_output_path(item, active_config)
        if final_path.exists() and not active_config.overwrite:
            _report(100.0, f"Übersprungen (existiert bereits): {final_path.name}", stage="Fertig")
            return {
                "ok": True,
                "message": f"Übersprungen (existiert bereits): {final_path.name}",
                "output_path": str(final_path),
            }

        temp_root = Path(active_config.temp_dir)
        temp_root.mkdir(parents=True, exist_ok=True)
        ep_temp_dir = Path(tempfile.mkdtemp(prefix="ep_", dir=str(temp_root)))

        try:
            # [1/4] Resolve AniWorld episode page into per-language hoster candidates
            _report(0.0, "Episodenseite wird geladen...", stage="Auflösen")
            sources = resolve_episode_sources(url, active_config)
            target_languages = select_target_languages(sources.by_language, active_config)
            if not target_languages:
                return {
                    "ok": False,
                    "error": "Keine passenden Sprachquellen für diese Episode gefunden.",
                }
            _report(
                5.0,
                f"Quellen gefunden ({len(target_languages)} Sprache(n))",
                stage="Auflösen",
            )

            # [2/4] Sniff actual stream manifest URLs via tools.extractor.StreamDetector
            def _on_extract_progress(completed: int, total: int, msg: str) -> None:
                frac = (completed / total) if total > 0 else 0.0
                _report(5.0 + frac * 10.0, msg, stage="Extrahieren")

            extraction = extract_streams_for_languages(
                target_languages,
                sources.by_language,
                active_config,
                progress_callback=_on_extract_progress,
            )
            if not extraction.streams:
                detail = "; ".join(extraction.errors) if extraction.errors else "unbekannte Ursache"
                return {
                    "ok": False,
                    "error": f"Kein Stream gefunden: {detail}",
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
                    f"{profile.label} ({extracted.hoster}): Starte Download...",
                    stage="Download",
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
                        msg = f"{label} ({hoster}): {detail}" if detail else f"{label} ({hoster})"
                        _report(overall, msg, stage="Download")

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
                    dl_errors.append(f"{profile.label}: {last_err}")

            if not downloaded_variants:
                detail = "; ".join(dl_errors) if dl_errors else "unbekannter Download-Fehler"
                return {
                    "ok": False,
                    "error": f"Download fehlgeschlagen: {detail}",
                }

            # [4/4] Finalize single variant or merge multiple variants with MkvMerger
            if len(downloaded_variants) > 1:
                _report(90.0, "Führe Tonspuren zusammen...", stage="Merge")

                def _on_merge_progress(pct: float, detail: str) -> None:
                    clamped = max(0.0, min(100.0, float(pct)))
                    _report(90.0 + (clamped / 100.0) * 9.0, detail, stage="Merge")

                merge_cb = _on_merge_progress
            else:
                _report(98.0, "Speichere fertige MKV-Datei...", stage="Finalisieren")
                merge_cb = None

            summary = merge_episode_variants(
                downloaded_variants,
                final_path,
                active_config,
                temp_dir=ep_temp_dir,
                progress_callback=merge_cb,
            )

            lang_labels = ", ".join(v.label for v in downloaded_variants)
            if summary.merged:
                message = (
                    f"Fertig ({lang_labels}, gemergt mit {summary.backend}): "
                    f"{summary.output_path.name}"
                )
            else:
                message = f"Fertig ({lang_labels}): {summary.output_path.name}"

            return {
                "ok": True,
                "message": message,
                "output_path": str(summary.output_path),
                "warnings": list(summary.warnings),
            }
        finally:
            if not active_config.keep_temp_files and ep_temp_dir.exists():
                shutil.rmtree(ep_temp_dir, ignore_errors=True)
