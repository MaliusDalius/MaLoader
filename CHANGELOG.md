# Changelog

All notable changes to this project will be documented in this file.

## [0.2.0] - 2026-12-27

### Added
- **Installable `maloader` CLI & Standalone Releases**: Added `pyproject.toml` (`maloader` console entry point), `scripts/build_release.py` (PyInstaller `--onefile` archives + SHA-256 checksums), and multi-OS GitHub Actions release builds (Windows, Linux, macOS + Python wheel/sdist).
- **Quiet Single-Line Terminal Progress, CLI & Interactive TUI**: Replaced noisy terminal logs with an in-place single-line progress bar (`src/terminal_ui.py`), silenced HTTP/`yt-dlp` spam by default (`--verbose` restores full logs), and added subcommands (`search`, `info`, `download`, `merge`, `probe`, `tui`) plus an interactive terminal UI (`src/tui.py`).
- **Download & Merge All Available Languages**: Added `download_all_languages` / `--all-languages` (and `--no-dedupe-audio`) across Web UI, TUI, CLI, resolver, and merger bridge to automatically fetch all available dub/sub variants of an episode and mux them into one `.mkv`.
- **Real Stream Quality Inspection (`ffprobe`)**: Added `src/quality_probe.py`, `maloader probe`, TUI `[6] Inspect Quality`, and Web UI `POST /api/probe` + Quality column to inspect actual resolution, FPS, video/audio codecs, bitrates, channels, and HLS master variants.

### Changed
- **End-to-End Orchestration & Web UI Sync**: Wired `src/` modules (`config`, `resolver`, `extractor_bridge`, `downloader`, `merger_bridge`, `pipeline`, `main`) cleanly into the updated `tools/ui` live progress, settings, and standalone MKV merger APIs.

## [0.1.0] - 2026-12-20

### Added
- **Local Web UI (`tools/ui`)**: Flask interface with Catalog browsing/search, season and dub/sub availability matrix, sequential Queue with live progress, standalone MKV Merger tab, and live Settings & System Status.
- **Localization (`i18n.py`, `locales/`)**: English (`en`) and German (`de`) UI translations with structured `AppError` handling.
- **Stream Detector (`tools/extractor`)**: Zero-dependency headless Chromium CDP client for sniffing `.m3u8` and `.mpd` manifests, including cross-origin iframes.
- **Downloader (`src/downloader.py`)**: `yt-dlp` integration (Python API with CLI fallback), automatic `FFmpeg` fallback, real-time progress reporting, and ISO 639-2/T stream tagging.
- **Lossless MKV Merger (`tools/merger/mkv_merger`)**: Quality-aware multi-audio/subtitle track selection with `mkvmerge` and `FFmpeg` backends plus manual muxing support.
- **CI & Releases**: Automated GitHub Actions workflows for running tests (`ci.yml`) and publishing releases on `v*` tags (`release.yml`).
