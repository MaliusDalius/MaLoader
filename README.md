# MaLoader

A local web UI and automated pipeline to browse anime catalogs, detect HLS/DASH stream URLs, download episodes with `yt-dlp` or `FFmpeg`, and merge multi-audio `.mkv` files losslessly.

- **Latest release:** [v0.2.0](https://github.com/MaliusDalius/MaLoader/releases/tag/v0.2.0)
- **License:** [MIT](LICENSE)
- **Changelog:** [CHANGELOG.md](CHANGELOG.md)

## Features

- **Local Web UI (`tools/ui`)**:
  - **Catalog**: Browse popular, newly added, or A–Z titles, search live, and inspect seasons, episodes, and dub/sub availability.
  - **Sequential Queue**: Process selected episodes one at a time with live progress (percent, speed, ETA, HLS fragments, stage), reordering, graceful stop, and retry.
  - **MKV Merger**: Standalone tab to manually mux video, audio, and subtitle files (or mixed tracks) with language, title, and default-track metadata.
  - **Settings & System Status**: Configure output folder, folder organization, language & hoster priorities, backends, and concurrency at runtime.
- **Localization (`i18n.py`, `locales/`)**: Built-in English (`en`) and German (`de`) UI translations.
- **Headless Stream Detector (`tools/extractor`)**: Zero-dependency Python CDP client that sniffs `.m3u8` / `.mpd` manifests (including cross-origin iframes) via Chrome, Edge, Chromium, or Brave.
- **Downloader (`src/downloader.py`)**: Uses `yt-dlp` (Python API, falling back to CLI) with automatic `FFmpeg` fallback and ISO 639-2/T stream tagging.
- **Lossless MKV Merger (`tools/merger/mkv_merger`)**: Zero-dependency library that selects the highest-quality video, audio, and subtitle tracks per language, preferring `mkvmerge` with automatic `FFmpeg` fallback.

## Screenshots

| Catalog | Queue (Live Progress) |
| :---: | :---: |
| ![Catalog](docs/screenshots/catalog.png) | ![Queue](docs/screenshots/queue.png) |

| MKV Merger | Settings |
| :---: | :---: |
| ![MKV Merger](docs/screenshots/merger.png) | ![Settings](docs/screenshots/settings.png) |

## Quickstart

### Prerequisites

- **Python 3.10+**
- **Chromium-based browser** (Google Chrome, Microsoft Edge, Chromium, or Brave)
- **FFmpeg & FFprobe** (required for tagging, fallback downloads, and merging when `mkvmerge` is absent)
- **MKVToolNix (`mkvmerge`)** *(optional, recommended for best Matroska support)*

### Installation

Install as a regular CLI command (`maloader`) via `pip`:

```bash
git clone https://github.com/MaliusDalius/MaLoader.git
cd MaLoader
pip install .
```

Or download a **standalone release binary** (`maloader.exe` on Windows, `maloader` on Linux/macOS) from [GitHub Releases](https://github.com/MaliusDalius/MaLoader/releases) — no Python installation required (a Chromium browser and FFmpeg/ffprobe are still needed on the system).

To build a standalone binary locally:

```bash
pip install pyinstaller
python scripts/build_release.py
```

Install external media tools:

```powershell
# Windows
winget install Gyan.FFmpeg
winget install MoritzBunkus.MKVToolNix   # optional
```

```bash
# macOS
brew install ffmpeg
brew install mkvtoolnix                   # optional
```

```bash
# Linux (Debian/Ubuntu)
sudo apt install ffmpeg mkvtoolnix
```

### Check & Run

```bash
# Verify browser, downloader, and merger availability
maloader --check

# Start MaLoader and open the Web UI at http://127.0.0.1:5050
maloader
```

*(You can also run `python src/main.py` directly from a source checkout.)*

## Usage

### Web UI

1. Open `http://127.0.0.1:5050` (launched automatically unless `--no-browser` is passed).
2. Browse or search in **Catalog**, click **Check** in the **Quality** column to inspect real `ffprobe` resolution/codec/audio specs per language, and select episodes, seasons, or entire series.
3. Switch to **Queue** and click **Start** to resolve, extract, download, tag, and merge episodes sequentially with live progress.
4. Optionally use **MKV Merger** for manual muxing or **Settings** to enable **Download all available languages**, adjust priorities, folders, and backends.

### Interactive TUI & CLI

MaLoader suppresses verbose HTTP/Werkzeug polling logs and raw `yt-dlp` output by default, showing a single in-place updating status bar per episode.

```bash
# Interactive terminal UI (TUI)
maloader --tui
maloader tui

# Search catalog & inspect series details
maloader search "Attack on Titan"
maloader info attack-on-titan --season 1

# Inspect real video/audio resolution & bitrate (episode, anime, or local file)
maloader probe attack-on-titan -s 1 -e 1
maloader probe downloads/episode.mkv

# Download specific episodes and automatically merge ALL available dub/sub languages
maloader download attack-on-titan -s 1 -e 1-3 --all-languages
maloader download "https://aniworld.to/anime/attack-on-titan/staffel-1/episode-1"

# Merge local media files manually
maloader merge ep_de.mkv ep_jp.mkv -l ger -l jpn --default-index 1 -o merged.mkv
```

### CLI Options

```text
maloader [command] [options]

Commands:
  web                        Start the local Web UI (default)
  tui                        Start the interactive terminal UI (TUI)
  check                      Run system check and exit
  search QUERY               Search catalog (--json for machine-readable output)
  info TARGET                Show series metadata & episodes (-s, --json)
  probe TARGET               Inspect real video/audio quality via ffprobe (-s, -e, --preferred-only, --json)
  download TARGET [TARGET..] Download URLs, series URLs, or slugs (-s, -e, --all-seasons)
  merge INPUT [INPUT..]      Merge files into an MKV (-o, -l, -t, --default-index, --delete-sources)

Common options:
  -V, --version              Show version and exit
  --tui                      Start the interactive terminal UI (TUI)
  --check                    Run system check (browser, downloader, merger) and exit
  --host HOST                Bind host (default: 127.0.0.1)
  --port PORT                Port (default: 5050)
  --base-url URL             Default catalog base URL (default: https://aniworld.to)
  --no-browser               Do not open a browser window on startup
  -o, --output-dir PATH      Output folder for finished MKV files (default: downloads)
  --languages LIST           Comma-separated priority (e.g. ger-dub,eng-dub,ger-sub)
  --all-languages            Download and merge all available dub/sub languages
  --no-dedupe-audio          Keep redundant variants sharing the same audio language
  --single-language          Download only the first matching language (no merge)
  --downloader BACKEND       auto | yt-dlp | ffmpeg (default: auto)
  --merger-backend BACKEND   auto | mkvmerge | ffmpeg (default: auto)
  --timeout SECONDS          Extractor timeout per hoster (default: 20.0)
  --headed                   Run the extractor browser with a visible window
  --no-overwrite             Skip existing output MKV files
  --keep-temp                Keep temporary single-language files after merging
  --quiet                    Suppress the live terminal progress bar
  --verbose                  Show verbose HTTP (Werkzeug) and yt-dlp output
  --lang en|de               Message language for CLI/TUI output (default: en)
```

### Running Tests

```bash
python -m unittest discover -s src/tests -v
python -m unittest discover -s tools/ui/tests -v
```

```bash
# Merger tests (run from tools/merger)
cd tools/merger
python -m unittest discover -s tests -v
```

## Project Structure

```text
MaLoader/
├── .github/workflows/       # CI and tag-based release workflows
├── CHANGELOG.md             # Release history
├── LICENSE                  # MIT license
├── docs/screenshots/        # Web UI screenshots
├── i18n.py                  # Localization helper and structured AppError
├── locales/                 # Translation catalogs (en.json, de.json)
├── requirements.txt         # Python runtime dependencies
├── src/
│   ├── main.py              # CLI & UI entry point, preflight check, status provider
│   ├── config.py            # AppConfig, language profiles, output path helpers
│   ├── resolver.py          # Episode hoster link parser & language selector
│   ├── extractor_bridge.py  # StreamDetector integration
│   ├── downloader.py        # yt-dlp / FFmpeg downloader with live progress & tagging
│   ├── merger_bridge.py     # MkvMerger integration & manual muxing handler
│   ├── pipeline.py          # End-to-end sequential episode pipeline
│   └── tests/               # Pipeline, i18n, and integration tests
└── tools/
    ├── ui/                  # Standalone Flask web UI, queue, and settings manager
    ├── extractor/           # Zero-dependency headless CDP stream detector
    └── merger/              # Zero-dependency mkv_merger library & CLI
```

## License

MIT License — see [LICENSE](LICENSE).

## Disclaimer

This project is intended solely for **educational and personal use**.

- MaLoader does **not** host, store, index, or distribute any copyrighted media.
- MaLoader does **not** bypass DRM, CAPTCHAs, anti-bot challenges, or access controls.
- MaLoader is an independent open-source project and is not affiliated with, endorsed by, or connected to AniWorld or any third-party website or hosting provider.
- You are solely responsible for ensuring that your use of this software complies with applicable copyright laws and the terms of service of any website you access.
