# Changelog

All notable changes to this project will be documented in this file.

## [0.1.0] - 2026-12-20

### Added
- **Local Web UI (`tools/ui`)**: Flask interface with Catalog browsing/search, season and dub/sub availability matrix, sequential Queue with live progress, standalone MKV Merger tab, and live Settings & System Status.
- **Localization (`i18n.py`, `locales/`)**: English (`en`) and German (`de`) UI translations with structured `AppError` handling.
- **Stream Detector (`tools/extractor`)**: Zero-dependency headless Chromium CDP client for sniffing `.m3u8` and `.mpd` manifests, including cross-origin iframes.
- **Downloader (`src/downloader.py`)**: `yt-dlp` integration (Python API with CLI fallback), automatic `FFmpeg` fallback, real-time progress reporting, and ISO 639-2/T stream tagging.
- **Lossless MKV Merger (`tools/merger/mkv_merger`)**: Quality-aware multi-audio/subtitle track selection with `mkvmerge` and `FFmpeg` backends plus manual muxing support.
- **CI & Releases**: Automated GitHub Actions workflows for running tests (`ci.yml`) and publishing releases on `v*` tags (`release.yml`).
