# Stream Detector (`stream_detector.py`)

Minimal CLI and Python library for sniffing HLS (`.m3u8`) and DASH (`.mpd`) stream manifest URLs via headless Chromium.

## Features

- **Zero external Python dependencies**: standard library only (`asyncio` + raw Chrome DevTools Protocol WebSocket client).
- **Single browser process**: uses `--headless=new` (Chrome, Edge, Chromium, or Brave) with an isolated context and parallel tabs (`-c` / `concurrency`).
- **Early stop & asset blocking**: blocks images/fonts and closes each tab immediately after the first manifest hit (disable with `--all`).
- **Cross-origin iframe support (OOPIF)**: detects streams inside embedded players (`<iframe>`), matches manifest MIME types (`application/vnd.apple.mpegurl`, `application/dash+xml`), and triggers optional autoplay.

## Requirements

- Python 3.10+
- Google Chrome, Microsoft Edge, Chromium, or Brave (override with `--browser` or `CHROME_PATH`).

## CLI Usage

```bash
# Single URL
python tools/extractor/stream_detector.py "https://example.com/video"

# Multiple URLs from file or stdin
python tools/extractor/stream_detector.py -f urls.txt -c 6 -t 12
cat urls.txt | python tools/extractor/stream_detector.py --ndjson

# Collect all matching manifests as JSON
python tools/extractor/stream_detector.py --json --all "https://example.com/video1" "https://example.com/video2"
```

Options:
- `-f, --file`: text file with one URL per line (`#` comments and blank lines ignored).
- `-c, --concurrency`: max parallel tabs (default: `4`).
- `-t, --timeout`: per-URL timeout in seconds (default: `15.0`).
- `--formats`: comma-separated formats `m3u8,mpd` (default: `m3u8,mpd`).
- `--all`: collect all matching manifests until timeout instead of stopping at the first hit.
- `--settle-ms`: optional milliseconds to wait after a non-master hit for a master manifest (default: `0`).
- `--no-autoplay`: disable automatic play-button clicks / `video.play()`.
- `--no-block-assets`: do not block images and fonts.
- `--browser`: explicit path to Chrome/Edge/Chromium executable.
- `--headed`: run the browser with a visible window instead of headless mode.
- `--json` / `--ndjson`: structured JSON output (`url`, `streams`, `error`).

## Python API

Async (shared browser instance):

```python
import asyncio
from tools.extractor import StreamDetector

async def main() -> None:
    urls = ["https://example.com/video1", "https://example.com/video2"]
    async with StreamDetector(concurrency=4, timeout=15.0) as detector:
        async for result in detector.iter_detect(urls):
            print(result.url, "->", result.stream)

asyncio.run(main())
```

Sync (single URL):

```python
from tools.extractor import detect_stream_sync

res = detect_stream_sync("https://example.com/video")
print(res.stream)
```
