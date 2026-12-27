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

from i18n import SUPPORTED_LANGS, t
from src import __version__
from src.config import AppConfig, build_episode_output_path
from src.downloader import detect_downloader_status, download_stream
from src.pipeline import EpisodePipeline
from src.terminal_ui import TerminalStatusDisplay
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
        if downloader.yt_dlp_python:
            dl_detail_key = "status.detail.yt_dlp_python"
            dl_detail_params: dict[str, Any] = {}
            dl_detail = t(dl_detail_key, "en")
        elif downloader.yt_dlp_cli:
            dl_detail_key = "status.detail.cli_path"
            dl_detail_params = {"path": str(downloader.yt_dlp_cli)}
            dl_detail = str(downloader.yt_dlp_cli)
        else:
            dl_detail_key = None
            dl_detail_params = {}
            dl_detail = "pip install yt-dlp"
    elif effective_cfg.downloader_backend == "ffmpeg":
        downloader_ok = downloader.ffmpeg_path is not None
        active_dl_backend = "ffmpeg" if downloader_ok else None
        dl_detail_key = None
        dl_detail_params = {}
        dl_detail = str(downloader.ffmpeg_path) if downloader_ok else "winget install Gyan.FFmpeg"
    else:
        downloader_ok = downloader.available_backend is not None
        active_dl_backend = downloader.available_backend
        if downloader.yt_dlp_python:
            dl_detail_key = "status.detail.yt_dlp_python_installed"
            dl_detail_params = {}
            dl_detail = t(dl_detail_key, "en")
        elif downloader.yt_dlp_cli:
            dl_detail_key = "status.detail.yt_dlp_cli"
            dl_detail_params = {"path": str(downloader.yt_dlp_cli)}
            dl_detail = t(dl_detail_key, "en", **dl_detail_params)
        elif downloader.ffmpeg_path is not None:
            dl_detail_key = "status.detail.ffmpeg_fallback"
            dl_detail_params = {"path": str(downloader.ffmpeg_path)}
            dl_detail = t(dl_detail_key, "en", **dl_detail_params)
        else:
            dl_detail_key = "status.detail.no_downloader"
            dl_detail_params = {}
            dl_detail = t(dl_detail_key, "en")

    if effective_cfg.merger_backend == "mkvmerge":
        merger_ok = merger_env.mkvmerge_available
        active_merger_backend = "mkvmerge" if merger_ok else None
        if merger_ok:
            merger_detail_key: str | None = None
            merger_detail_params: dict[str, Any] = {}
            merger_detail = str(merger_env.paths.mkvmerge)
        else:
            merger_detail_key = "status.detail.mkvtoolnix_missing"
            merger_detail_params = {}
            merger_detail = t(merger_detail_key, "en")
    elif effective_cfg.merger_backend == "ffmpeg":
        merger_ok = ffmpeg_ready
        active_merger_backend = "ffmpeg" if merger_ok else None
        if merger_ok:
            merger_detail_key = None
            merger_detail_params = {}
            merger_detail = str(merger_env.paths.ffmpeg)
        else:
            merger_detail_key = "status.detail.ffmpeg_missing"
            merger_detail_params = {}
            merger_detail = t(merger_detail_key, "en")
    else:
        merger_ok = merger_env.recommended_backend is not None
        active_merger_backend = merger_env.recommended_backend
        if merger_ok:
            merger_detail_key = "status.detail.recommended_backend"
            merger_detail_params = {"backend": merger_env.recommended_backend}
            merger_detail = t(merger_detail_key, "en", **merger_detail_params)
        else:
            merger_detail_key = "status.detail.no_merger"
            merger_detail_params = {}
            merger_detail = t(merger_detail_key, "en")

    if downloader.yt_dlp_python:
        yt_dlp_detail_key: str | None = "status.detail.yt_dlp_python_installed"
        yt_dlp_detail_params: dict[str, Any] = {}
        yt_dlp_detail = t(yt_dlp_detail_key, "en")
    elif downloader.yt_dlp_cli is not None:
        yt_dlp_detail_key = "status.detail.cli_path"
        yt_dlp_detail_params = {"path": str(downloader.yt_dlp_cli)}
        yt_dlp_detail = t(yt_dlp_detail_key, "en", **yt_dlp_detail_params)
    else:
        yt_dlp_detail_key = None
        yt_dlp_detail_params = {}
        yt_dlp_detail = "pip install yt-dlp"

    return {
        "ok": browser_ok and downloader_ok and merger_ok,
        "browser": {
            "available": browser_ok,
            "status_key": "status.ready" if browser_ok else "status.missing",
            "status": t("status.ready" if browser_ok else "status.missing", "en"),
            "path": browser_path,
            "error": browser_error,
        },
        "downloader": {
            "available": downloader_ok,
            "status_key": "status.ready" if downloader_ok else "status.missing",
            "status": t("status.ready" if downloader_ok else "status.missing", "en"),
            "backend": active_dl_backend,
            "detail_key": dl_detail_key,
            "detail_params": dl_detail_params,
            "detail": dl_detail,
        },
        "yt_dlp": {
            "available": has_yt_dlp,
            "status_key": (
                "status.ready"
                if has_yt_dlp
                else ("status.missing" if effective_cfg.downloader_backend == "yt-dlp" else "status.optional")
            ),
            "status": t(
                "status.ready"
                if has_yt_dlp
                else ("status.missing" if effective_cfg.downloader_backend == "yt-dlp" else "status.optional"),
                "en",
            ),
            "detail_key": yt_dlp_detail_key,
            "detail_params": yt_dlp_detail_params,
            "detail": yt_dlp_detail,
        },
        "merger": {
            "available": merger_ok,
            "status_key": "status.ready" if merger_ok else "status.missing",
            "status": t("status.ready" if merger_ok else "status.missing", "en"),
            "backend": active_merger_backend,
            "detail_key": merger_detail_key,
            "detail_params": merger_detail_params,
            "detail": merger_detail,
        },
        "mkvmerge": {
            "available": merger_env.mkvmerge_available,
            "status_key": (
                "status.ready"
                if merger_env.mkvmerge_available
                else ("status.missing" if effective_cfg.merger_backend == "mkvmerge" else "status.optional")
            ),
            "status": t(
                "status.ready"
                if merger_env.mkvmerge_available
                else ("status.missing" if effective_cfg.merger_backend == "mkvmerge" else "status.optional"),
                "en",
            ),
            "version": merger_env.paths.mkvmerge_version,
            "path": str(merger_env.paths.mkvmerge) if merger_env.paths.mkvmerge else None,
            "detail": None if merger_env.mkvmerge_available else "winget install MoritzBunkus.MKVToolNix",
        },
        "ffmpeg": {
            "available": ffmpeg_ready,
            "status_key": "status.ready" if ffmpeg_ready else "status.missing",
            "status": t("status.ready" if ffmpeg_ready else "status.missing", "en"),
            "version": merger_env.paths.ffmpeg_version,
            "path": str(merger_env.paths.ffmpeg) if merger_env.paths.ffmpeg else None,
            "detail_key": None if ffmpeg_ready else "status.detail.ffmpeg_missing",
            "detail_params": {},
            "detail": None if ffmpeg_ready else t("status.detail.ffmpeg_missing", "en"),
        },
    }


def create_ui_app(
    config: AppConfig | None = None,
    *,
    pipeline: EpisodePipeline | None = None,
    terminal_display: TerminalStatusDisplay | None = None,
) -> Flask:
    """Create the Flask UI app fully wired to EpisodePipeline, settings, and status."""
    active_pipeline = pipeline or EpisodePipeline(config, terminal_display=terminal_display)
    if pipeline is not None and terminal_display is not None:
        active_pipeline.set_terminal_display(terminal_display)
    initial_cfg = active_pipeline.config

    def _on_settings_change(updated: dict[str, Any]) -> None:
        active_pipeline.update_from_ui_settings(updated)

    def _status_provider(current: dict[str, Any]) -> dict[str, Any]:
        return build_ui_status(current, base_config=active_pipeline.config)

    return create_app(
        on_item=active_pipeline.process_episode,
        on_merge=active_pipeline.merge_job,
        on_probe=active_pipeline.probe_episode,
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

    lines = ["=== MaLoader System Check ==="]
    if browser_ok:
        lines.append(f"[OK]      Browser (Extractor): {browser_path}")
    else:
        lines.append(f"[MISSING] Browser (Extractor): {browser_error}")

    if downloader_ok:
        if downloader.yt_dlp_python or downloader.yt_dlp_cli is not None:
            detail = "yt-dlp Python API" if downloader.yt_dlp_python else f"yt-dlp CLI ({downloader.yt_dlp_cli})"
            lines.append(f"[OK]      Downloader:          {detail}")
        else:
            lines.append(
                f"[OK]      Downloader:          ffmpeg fallback ({downloader.ffmpeg_path}) "
                "[Tip: 'pip install yt-dlp' for best compatibility]"
            )
    else:
        lines.append(
            "[MISSING] Downloader:          Neither yt-dlp ('pip install yt-dlp') "
            "nor FFmpeg ('winget install Gyan.FFmpeg') was found."
        )

    if merger_ok:
        active = (
            "mkvmerge"
            if cfg.merger_backend == "mkvmerge"
            else ("ffmpeg" if cfg.merger_backend == "ffmpeg" else merger_env.recommended_backend)
        )
        lines.append(f"[OK]      MKV Merger:          {active}")
    else:
        lines.append(f"[MISSING] MKV Merger:          {merger_env.install_hints}")

    lines.append(f"[INFO]    Download folder:     {cfg.download_dir}")
    lines.append(
        f"[INFO]    Languages:           {', '.join(cfg.preferred_languages)} "
        f"(Merge: {'on' if cfg.merge_languages else 'off'})"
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
    out_path = Path(output_dir)
    cfg = config or AppConfig(download_dir=out_path, temp_dir=out_path / ".tmp")
    target_path = build_episode_output_path(item, cfg)
    return download_stream(m3u8_url, target_path, config=cfg)


def process_episode(url: str, item: dict[str, Any]) -> dict[str, Any]:
    """Convenience callback processing one episode through the default EpisodePipeline."""
    return EpisodePipeline().process_episode(url, item)


def _add_common_options(
    parser: argparse.ArgumentParser,
    *,
    suppress_defaults: bool = False,
    include_lang: bool = True,
    include_output_dir: bool = True,
) -> None:
    defaults = AppConfig()
    sup = argparse.SUPPRESS

    parser.add_argument(
        "--host",
        default=sup if suppress_defaults else defaults.host,
        help=f"Bind host (default: {defaults.host})",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=sup if suppress_defaults else defaults.port,
        help=f"Port (default: {defaults.port})",
    )
    parser.add_argument(
        "--base-url",
        default=sup if suppress_defaults else defaults.base_url,
        help=f"Default base URL for catalog/UI (default: {defaults.base_url})",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Do not automatically open the browser on startup.",
    )
    if include_output_dir:
        parser.add_argument(
            "-o",
            "--output-dir",
            type=Path,
            default=sup if suppress_defaults else defaults.download_dir,
            help=f"Output directory for finished MKV files (default: {defaults.download_dir})",
        )
    else:
        parser.add_argument(
            "--output-dir",
            type=Path,
            default=sup if suppress_defaults else defaults.download_dir,
            help=f"Temp/working base directory (default: {defaults.download_dir})",
        )
    parser.add_argument(
        "--languages",
        default=sup if suppress_defaults else ",".join(defaults.preferred_languages),
        help="Comma-separated language priority (e.g. ger-dub,eng-dub,ger-sub).",
    )
    parser.add_argument(
        "--all-languages",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Automatically download and merge all available dub/sub languages.",
    )
    parser.add_argument(
        "--no-dedupe-audio",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Keep redundant language variants even if they share the same audio language.",
    )
    parser.add_argument(
        "--single-language",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Download only the first matching language (disable multi-audio merge).",
    )
    parser.add_argument(
        "--downloader",
        choices=("auto", "yt-dlp", "ffmpeg"),
        default=sup if suppress_defaults else defaults.downloader_backend,
        help="Download backend (default: auto).",
    )
    parser.add_argument(
        "--merger-backend",
        choices=("auto", "mkvmerge", "ffmpeg"),
        default=sup if suppress_defaults else defaults.merger_backend,
        help="MKV merger backend (default: auto).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=sup if suppress_defaults else defaults.extractor_timeout,
        help=f"Stream extractor timeout per hoster in seconds (default: {defaults.extractor_timeout}).",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Launch the extractor browser visibly instead of headless.",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Keep temporary single-language files after merging.",
    )
    parser.add_argument(
        "--no-overwrite",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Skip already existing output MKV files.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Show verbose HTTP (Werkzeug) and yt-dlp output.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        default=sup if suppress_defaults else False,
        help="Suppress the live terminal progress bar.",
    )
    if include_lang:
        parser.add_argument(
            "--lang",
            choices=SUPPORTED_LANGS,
            default=sup if suppress_defaults else "en",
            help="Message language for CLI/TUI output (default: en).",
        )


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for MaLoader (Web UI, TUI, and CLI subcommands)."""
    parser = argparse.ArgumentParser(
        prog="maloader",
        description="MaLoader: Web UI, interactive TUI, and CLI for downloading and merging anime episodes.",
    )
    _add_common_options(parser, suppress_defaults=False)
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"maloader {__version__}",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run only the system check (browser, downloader, MKV merger) and exit.",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="Launch the interactive terminal UI (TUI) instead of the Web UI.",
    )

    subparsers = parser.add_subparsers(dest="command")

    p_web = subparsers.add_parser("web", help="Start the local Web UI (default).")
    _add_common_options(p_web, suppress_defaults=True)

    p_tui = subparsers.add_parser("tui", help="Start the interactive terminal UI (TUI).")
    _add_common_options(p_tui, suppress_defaults=True)

    p_check = subparsers.add_parser("check", help="Run the system check and exit.")
    _add_common_options(p_check, suppress_defaults=True)

    p_search = subparsers.add_parser("search", help="Search the catalog from the terminal.")
    p_search.add_argument("query", help="Anime title search query.")
    p_search.add_argument("--json", action="store_true", help="Print results as JSON.")
    _add_common_options(p_search, suppress_defaults=True)

    p_info = subparsers.add_parser("info", help="Show series metadata, seasons, and episodes.")
    p_info.add_argument("target", help="Anime slug or series URL.")
    p_info.add_argument("-s", "--season", help="Specific season number or 'filme'.")
    p_info.add_argument("--json", action="store_true", help="Print output as JSON.")
    _add_common_options(p_info, suppress_defaults=True)

    p_dl = subparsers.add_parser("download", help="Download episode URL(s), series URL(s), or slug(s).")
    p_dl.add_argument("targets", nargs="+", help="One or more episode URLs, series URLs, or anime slugs.")
    p_dl.add_argument("-s", "--season", help="Season number(s), comma-separated, 'filme', or 'all'.")
    p_dl.add_argument("-e", "--episodes", help="Episode selection (e.g. '1,3-5', '5-', '-3', 'all').")
    p_dl.add_argument("--all-seasons", action="store_true", help="Download all available seasons and movies.")
    _add_common_options(p_dl, suppress_defaults=True)

    p_probe = subparsers.add_parser("probe", help="Inspect real video/audio quality via ffprobe.")
    p_probe.add_argument("target", help="Episode URL, anime slug/URL, or local media file path.")
    p_probe.add_argument("-s", "--season", help="Season number or 'filme' (when target is a series).")
    p_probe.add_argument("-e", "--episodes", help="Episode selection (defaults to '1' for a series).")
    p_probe.add_argument("--preferred-only", action="store_true", help="Probe only preferred languages.")
    p_probe.add_argument("--json", action="store_true", help="Print quality report as JSON.")
    _add_common_options(p_probe, suppress_defaults=True)

    p_merge = subparsers.add_parser("merge", help="Merge video, audio, or subtitle files into an MKV.")
    p_merge.add_argument("inputs", nargs="+", help="Input media file paths.")
    p_merge.add_argument("-o", "--output", required=True, dest="output", help="Output MKV file path.")
    p_merge.add_argument("-l", "--lang", action="append", dest="lang", help="Track language code (repeatable).")
    p_merge.add_argument("-t", "--title", action="append", dest="title", help="Track title (repeatable).")
    p_merge.add_argument(
        "--default-index",
        type=int,
        default=1,
        help="1-based index of the default input track (default: 1).",
    )
    p_merge.add_argument(
        "--backend",
        choices=("auto", "mkvmerge", "ffmpeg"),
        help="Override merger backend for this job.",
    )
    p_merge.add_argument(
        "--delete-sources",
        action="store_true",
        help="Delete source files after a successful merge.",
    )
    p_merge.add_argument(
        "--ui-lang",
        choices=SUPPORTED_LANGS,
        default=argparse.SUPPRESS,
        help="Message language for CLI output.",
    )
    _add_common_options(p_merge, suppress_defaults=True, include_lang=False, include_output_dir=False)

    return parser


def config_from_args(args: argparse.Namespace) -> AppConfig:
    """Build an AppConfig from parsed CLI arguments."""
    defaults = AppConfig()
    raw_langs = getattr(args, "languages", ",".join(defaults.preferred_languages))
    languages = tuple(
        part.strip().lower() for part in str(raw_langs).split(",") if part.strip()
    )
    if not languages:
        languages = defaults.preferred_languages

    output_dir = Path(getattr(args, "output_dir", defaults.download_dir))
    download_all = bool(getattr(args, "all_languages", False))
    single_lang = bool(getattr(args, "single_language", False))
    return AppConfig(
        download_dir=output_dir,
        temp_dir=output_dir / ".tmp",
        host=getattr(args, "host", defaults.host),
        port=int(getattr(args, "port", defaults.port)),
        base_url=getattr(args, "base_url", defaults.base_url),
        open_browser=not bool(getattr(args, "no_browser", False)),
        preferred_languages=languages,
        download_all_languages=download_all,
        merge_languages=download_all or not single_lang,
        deduplicate_audio_languages=not bool(getattr(args, "no_dedupe_audio", False)),
        extractor_timeout=float(getattr(args, "timeout", defaults.extractor_timeout)),
        extractor_headless=not bool(getattr(args, "headed", False)),
        downloader_backend=getattr(args, "downloader", defaults.downloader_backend),
        merger_backend=getattr(args, "merger_backend", defaults.merger_backend),
        overwrite=not bool(getattr(args, "no_overwrite", False)),
        keep_temp_files=bool(getattr(args, "keep_temp", False)),
        verbose=bool(getattr(args, "verbose", False)),
    )


def _start_web_ui(config: AppConfig, pipeline: EpisodePipeline) -> int:
    def _on_settings_change(updated: dict[str, Any]) -> None:
        pipeline.update_from_ui_settings(updated)

    def _status_provider(current: dict[str, Any]) -> dict[str, Any]:
        return build_ui_status(current, base_config=pipeline.config)

    run_ui(
        on_item=pipeline.process_episode,
        on_merge=pipeline.merge_job,
        on_probe=pipeline.probe_episode,
        initial_settings=pipeline.config.to_ui_settings(),
        on_settings_change=_on_settings_change,
        status_provider=_status_provider,
        host=config.host,
        port=config.port,
        base_url=config.base_url,
        open_browser=config.open_browser,
        quiet_http=not config.verbose,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = config_from_args(args)
    command = getattr(args, "command", None)

    if getattr(args, "check", False) or command == "check":
        preflight = check_preflight(config)
        print(preflight["report"])
        return 0 if preflight["ready"] else 1

    if command == "search":
        from src.cli import cmd_search

        return cmd_search(args, config)

    if command == "info":
        from src.cli import cmd_info

        return cmd_info(args, config)

    if command == "download":
        from src.cli import cmd_download

        return cmd_download(args, config)

    if command == "probe":
        from src.cli import cmd_probe

        return cmd_probe(args, config)

    if command == "merge":
        from src.cli import cmd_merge

        return cmd_merge(args, config)

    if getattr(args, "tui", False) or command == "tui":
        from src.tui import run_tui

        display = TerminalStatusDisplay(enabled=not bool(getattr(args, "quiet", False)))
        pipeline = EpisodePipeline(config, terminal_display=display)
        return run_tui(
            config,
            pipeline=pipeline,
            display=display,
            lang=str(getattr(args, "lang", "en")),
            web_launcher=lambda active_pipe: _start_web_ui(active_pipe.config, active_pipe),
        )

    # Default / 'web' mode
    preflight = check_preflight(config)
    print(preflight["report"])
    display = TerminalStatusDisplay(enabled=not bool(getattr(args, "quiet", False)))
    pipeline = EpisodePipeline(config, terminal_display=display)
    return _start_web_ui(config, pipeline)


if __name__ == "__main__":
    raise SystemExit(main())
