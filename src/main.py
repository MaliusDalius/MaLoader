"""CLI and UI entry point wiring all MaLoader tools together."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

# Ensure both `python -m src.main` and `python src/main.py` can import `tools.*` and `src.*`.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import AppConfig, build_episode_output_path
from src.downloader import detect_downloader_status, download_stream
from src.pipeline import EpisodePipeline
from tools.extractor import find_browser
from tools.merger.mkv_merger import check_environment
from tools.ui import create_app, run_ui

if TYPE_CHECKING:
    from flask import Flask

DOWNLOAD_DIR = AppConfig().download_dir


def build_ui_status(
    settings: dict[str, Any] | None = None,
    *,
    base_config: AppConfig | None = None,
) -> dict[str, Any]:
    """Build the system status dictionary consumed by the UI Settings tab."""
    effective_cfg = (base_config or AppConfig()).with_ui_settings(settings)

    browser_path: str | None = None
    browser_error: str | None = None
    try:
        browser_path = find_browser(effective_cfg.browser_path)
    except FileNotFoundError as exc:
        browser_error = str(exc)

    downloader = detect_downloader_status()
    merger_env = check_environment()

    browser_ok = browser_path is not None
    has_yt_dlp = downloader.yt_dlp_python or downloader.yt_dlp_cli is not None
    ffmpeg_ready = merger_env.ffmpeg_available and merger_env.ffprobe_available

    if effective_cfg.downloader_backend == "yt-dlp":
        downloader_ok = has_yt_dlp
        active_dl_backend = "yt-dlp" if has_yt_dlp else None
        dl_detail = (
            "Python-API"
            if downloader.yt_dlp_python
            else (str(downloader.yt_dlp_cli) if downloader.yt_dlp_cli else "pip install yt-dlp")
        )
    elif effective_cfg.downloader_backend == "ffmpeg":
        downloader_ok = downloader.ffmpeg_path is not None
        active_dl_backend = "ffmpeg" if downloader_ok else None
        dl_detail = str(downloader.ffmpeg_path) if downloader_ok else "winget install Gyan.FFmpeg"
    else:
        downloader_ok = downloader.available_backend is not None
        active_dl_backend = downloader.available_backend
        if has_yt_dlp:
            dl_detail = (
                "yt-dlp Python-API"
                if downloader.yt_dlp_python
                else f"yt-dlp CLI ({downloader.yt_dlp_cli})"
            )
        elif downloader.ffmpeg_path is not None:
            dl_detail = f"FFmpeg-Fallback ({downloader.ffmpeg_path})"
        else:
            dl_detail = "Weder yt-dlp noch FFmpeg gefunden"

    if effective_cfg.merger_backend == "mkvmerge":
        merger_ok = merger_env.mkvmerge_available
        active_merger_backend = "mkvmerge" if merger_ok else None
        merger_detail = (
            str(merger_env.paths.mkvmerge)
            if merger_ok
            else "MKVToolNix fehlt (winget install MoritzBunkus.MKVToolNix)"
        )
    elif effective_cfg.merger_backend == "ffmpeg":
        merger_ok = ffmpeg_ready
        active_merger_backend = "ffmpeg" if merger_ok else None
        merger_detail = (
            str(merger_env.paths.ffmpeg)
            if merger_ok
            else "FFmpeg/FFprobe fehlt (winget install Gyan.FFmpeg)"
        )
    else:
        merger_ok = merger_env.recommended_backend is not None
        active_merger_backend = merger_env.recommended_backend
        merger_detail = (
            f"Empfohlenes Backend: {merger_env.recommended_backend}"
            if merger_ok
            else "Weder mkvmerge noch FFmpeg/FFprobe gefunden"
        )

    yt_dlp_detail = (
        "Python-API installiert"
        if downloader.yt_dlp_python
        else (
            f"CLI: {downloader.yt_dlp_cli}"
            if downloader.yt_dlp_cli is not None
            else "pip install yt-dlp"
        )
    )

    return {
        "ok": browser_ok and downloader_ok and merger_ok,
        "browser": {
            "available": browser_ok,
            "status": "Bereit" if browser_ok else "Fehlt",
            "path": browser_path,
            "error": browser_error,
        },
        "downloader": {
            "available": downloader_ok,
            "status": "Bereit" if downloader_ok else "Fehlt",
            "backend": active_dl_backend,
            "detail": dl_detail,
        },
        "yt_dlp": {
            "available": has_yt_dlp,
            "status": (
                "Bereit"
                if has_yt_dlp
                else ("Fehlt" if effective_cfg.downloader_backend == "yt-dlp" else "Optional")
            ),
            "detail": yt_dlp_detail,
        },
        "merger": {
            "available": merger_ok,
            "status": "Bereit" if merger_ok else "Fehlt",
            "backend": active_merger_backend,
            "detail": merger_detail,
        },
        "mkvmerge": {
            "available": merger_env.mkvmerge_available,
            "status": (
                "Bereit"
                if merger_env.mkvmerge_available
                else ("Fehlt" if effective_cfg.merger_backend == "mkvmerge" else "Optional")
            ),
            "version": merger_env.paths.mkvmerge_version,
            "path": str(merger_env.paths.mkvmerge) if merger_env.paths.mkvmerge else None,
            "detail": None if merger_env.mkvmerge_available else "winget install MoritzBunkus.MKVToolNix",
        },
        "ffmpeg": {
            "available": ffmpeg_ready,
            "status": "Bereit" if ffmpeg_ready else "Fehlt",
            "version": merger_env.paths.ffmpeg_version,
            "path": str(merger_env.paths.ffmpeg) if merger_env.paths.ffmpeg else None,
            "detail": None if ffmpeg_ready else "FFmpeg/FFprobe fehlt (winget install Gyan.FFmpeg)",
        },
    }


def create_ui_app(
    config: AppConfig | None = None,
    *,
    pipeline: EpisodePipeline | None = None,
) -> Flask:
    """Create the Flask UI app fully wired to EpisodePipeline, settings, and status."""
    active_pipeline = pipeline or EpisodePipeline(config)
    initial_cfg = active_pipeline.config

    def _on_settings_change(updated: dict[str, Any]) -> None:
        active_pipeline.update_from_ui_settings(updated)

    def _status_provider(current: dict[str, Any]) -> dict[str, Any]:
        return build_ui_status(current, base_config=active_pipeline.config)

    return create_app(
        on_item=active_pipeline.process_episode,
        on_merge=active_pipeline.merge_job,
        initial_settings=initial_cfg.to_ui_settings(),
        on_settings_change=_on_settings_change,
        status_provider=_status_provider,
        base_url=initial_cfg.base_url,
    )


def check_preflight(config: AppConfig | None = None) -> dict[str, Any]:
    """Verify browser, downloader, and merger availability and build a status report."""
    cfg = config or AppConfig()

    browser_path: str | None = None
    browser_error: str | None = None
    try:
        browser_path = find_browser(cfg.browser_path)
    except FileNotFoundError as exc:
        browser_error = str(exc)

    downloader = detect_downloader_status()
    merger_env = check_environment()

    browser_ok = browser_path is not None
    if cfg.downloader_backend == "yt-dlp":
        downloader_ok = downloader.yt_dlp_python or downloader.yt_dlp_cli is not None
    elif cfg.downloader_backend == "ffmpeg":
        downloader_ok = downloader.ffmpeg_path is not None
    else:
        downloader_ok = downloader.available_backend is not None

    if cfg.merger_backend == "mkvmerge":
        merger_ok = merger_env.mkvmerge_available
    elif cfg.merger_backend == "ffmpeg":
        merger_ok = merger_env.ffmpeg_available and merger_env.ffprobe_available
    else:
        merger_ok = merger_env.recommended_backend is not None

    lines = ["=== MaLoader System-Check ==="]
    if browser_ok:
        lines.append(f"[OK]     Browser (Extractor): {browser_path}")
    else:
        lines.append(f"[FEHLT]  Browser (Extractor): {browser_error}")

    if downloader_ok:
        if downloader.yt_dlp_python or downloader.yt_dlp_cli is not None:
            detail = "yt-dlp Python-API" if downloader.yt_dlp_python else f"yt-dlp CLI ({downloader.yt_dlp_cli})"
            lines.append(f"[OK]     Downloader:          {detail}")
        else:
            lines.append(
                f"[OK]     Downloader:          ffmpeg-Fallback ({downloader.ffmpeg_path}) "
                "[Tipp: 'pip install yt-dlp' für beste Kompatibilität]"
            )
    else:
        lines.append(
            "[FEHLT]  Downloader:          Weder yt-dlp ('pip install yt-dlp') "
            "noch FFmpeg ('winget install Gyan.FFmpeg') gefunden."
        )

    if merger_ok:
        active = (
            "mkvmerge"
            if cfg.merger_backend == "mkvmerge"
            else ("ffmpeg" if cfg.merger_backend == "ffmpeg" else merger_env.recommended_backend)
        )
        lines.append(f"[OK]     MKV-Merger:          {active}")
    else:
        lines.append(f"[FEHLT]  MKV-Merger:          {merger_env.install_hints}")

    lines.append(f"[INFO]   Download-Ordner:     {cfg.download_dir}")
    lines.append(
        f"[INFO]   Sprachen:            {', '.join(cfg.preferred_languages)} "
        f"(Merge: {'an' if cfg.merge_languages else 'aus'})"
    )

    ready = browser_ok and downloader_ok and merger_ok
    return {
        "ready": ready,
        "browser_ok": browser_ok,
        "browser_path": browser_path,
        "downloader_ok": downloader_ok,
        "downloader_backend": downloader.available_backend,
        "merger_ok": merger_ok,
        "merger_backend": merger_env.recommended_backend,
        "report": "\n".join(lines),
    }


def download_episode(
    m3u8_url: str,
    *,
    output_dir: Path | str = DOWNLOAD_DIR,
    item: dict[str, Any] | None = None,
    config: AppConfig | None = None,
) -> Path:
    """Convenience helper to download a single stream URL into ``output_dir``."""
    cfg = config or AppConfig(download_dir=Path(output_dir))
    if output_dir != DOWNLOAD_DIR and config is None:
        cfg.download_dir = Path(output_dir)
    target_path = build_episode_output_path(item, cfg)
    return download_stream(m3u8_url, target_path, config=cfg)


def process_episode(url: str, item: dict[str, Any]) -> dict[str, Any]:
    """Convenience callback processing one episode through the default EpisodePipeline."""
    return EpisodePipeline().process_episode(url, item)


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for MaLoader."""
    defaults = AppConfig()
    parser = argparse.ArgumentParser(
        prog="maloader",
        description="Startet die MaLoader-UI mit integriertem Resolver, Extractor, Downloader und MKV-Merger.",
    )
    parser.add_argument("--host", default=defaults.host, help=f"Bind-Host (Standard: {defaults.host})")
    parser.add_argument("--port", type=int, default=defaults.port, help=f"Port (Standard: {defaults.port})")
    parser.add_argument(
        "--base-url",
        default=defaults.base_url,
        help=f"Standard-Basis-URL für die UI (Standard: {defaults.base_url})",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Browser beim Start nicht automatisch öffnen.",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=defaults.download_dir,
        help=f"Zielordner für fertige MKV-Dateien (Standard: {defaults.download_dir})",
    )
    parser.add_argument(
        "--languages",
        default=",".join(defaults.preferred_languages),
        help="Kommagetrennte Sprachpriorität (z. B. ger-dub,eng-dub,ger-sub).",
    )
    parser.add_argument(
        "--single-language",
        action="store_true",
        help="Nur die erste passende Sprache herunterladen (kein Multi-Audio-Merge).",
    )
    parser.add_argument(
        "--downloader",
        choices=("auto", "yt-dlp", "ffmpeg"),
        default=defaults.downloader_backend,
        help="Download-Backend (Standard: auto).",
    )
    parser.add_argument(
        "--merger-backend",
        choices=("auto", "mkvmerge", "ffmpeg"),
        default=defaults.merger_backend,
        help="MKV-Merger-Backend (Standard: auto).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=defaults.extractor_timeout,
        help=f"Stream-Extractor-Timeout je Hoster in Sekunden (Standard: {defaults.extractor_timeout}).",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Extractor-Browser sichtbar statt headless starten.",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="Temporäre Einzeldateien nach dem Merge behalten.",
    )
    parser.add_argument(
        "--no-overwrite",
        action="store_true",
        help="Bereits vorhandene fertige MKV-Dateien überspringen.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Nur System-Check (Browser, Downloader, MKV-Merger) ausführen und beenden.",
    )
    return parser


def config_from_args(args: argparse.Namespace) -> AppConfig:
    """Build an AppConfig from parsed CLI arguments."""
    languages = tuple(
        part.strip().lower() for part in str(args.languages).split(",") if part.strip()
    )
    if not languages:
        languages = AppConfig().preferred_languages

    output_dir = Path(args.output_dir)
    return AppConfig(
        download_dir=output_dir,
        temp_dir=output_dir / ".tmp",
        host=args.host,
        port=args.port,
        base_url=args.base_url,
        open_browser=not args.no_browser,
        preferred_languages=languages,
        merge_languages=not args.single_language,
        extractor_timeout=args.timeout,
        extractor_headless=not args.headed,
        downloader_backend=args.downloader,
        merger_backend=args.merger_backend,
        overwrite=not args.no_overwrite,
        keep_temp_files=args.keep_temp,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = config_from_args(args)

    preflight = check_preflight(config)
    print(preflight["report"])

    if args.check:
        return 0 if preflight["ready"] else 1

    pipeline = EpisodePipeline(config)

    def _on_settings_change(updated: dict[str, Any]) -> None:
        pipeline.update_from_ui_settings(updated)

    def _status_provider(current: dict[str, Any]) -> dict[str, Any]:
        return build_ui_status(current, base_config=pipeline.config)

    run_ui(
        on_item=pipeline.process_episode,
        on_merge=pipeline.merge_job,
        initial_settings=config.to_ui_settings(),
        on_settings_change=_on_settings_change,
        status_provider=_status_provider,
        host=config.host,
        port=config.port,
        base_url=config.base_url,
        open_browser=config.open_browser,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
