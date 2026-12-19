# Stream Detector (`stream_detector.py`)

Minimaler, performanter CLI- & Library-Sniffer für HLS- (`.m3u8`) und DASH- (`.mpd`) Stream-URLs – analog zur Browser-Erweiterung *The Stream Detector*.

## Eigenschaften

- **Keine externen Python-Abhängigkeiten**: reine Python-Standardbibliothek (`asyncio` + direkter Chrome-DevTools-Protocol-WebSocket-Client).
- **Ein Browser-Prozess für beliebig viele URLs**: nutzt `--headless=new` von Chrome, Edge, Chromium oder Brave mit isoliertem Inkognito-Kontext und parallelen Tabs (`-c` / `concurrency`).
- **Frühzeitiger Abbruch & Asset-Blocking**: blockiert Bilder/Schriftarten und schließt jeden Tab sofort nach dem ersten gefundenen Stream-Manifest (optional deaktivierbar via `--all`).
- **Cross-Origin-Iframe-Support (OOPIF)**: erkennt Streams auch in eingebetteten Drittanbieter-Playern (`<iframe>`) sowie anhand von Content-Type-Headern (`application/vnd.apple.mpegurl`, `application/dash+xml`) und optionalem Autoplay-Klick.

## Voraussetzungen

- Python 3.10+
- Installiertes Google Chrome, Microsoft Edge, Chromium oder Brave (alternativ Pfad über `--browser` oder `CHROME_PATH`).

## CLI-Verwendung

Aus dem `MaLoader`-Projektroot (oder direkt aus `tools/extractor` ohne das Präfix `tools/extractor/`):

Einzelne URL (gibt pro Zeile die gefundene Stream-URL auf `stdout` aus):

```bash
python tools/extractor/stream_detector.py "https://example.com/video"
```

Mehrere URLs aus einer Datei oder über `stdin`:

```bash
python tools/extractor/stream_detector.py -f urls.txt -c 6 -t 12
type urls.txt | python tools/extractor/stream_detector.py --ndjson
```

JSON-Ausgabe oder alle gefundenen Manifeste sammeln:

```bash
python tools/extractor/stream_detector.py --json --all "https://example.com/video1" "https://example.com/video2"
```

Wichtige Optionen:
- `-f, --file`: Datei mit einer URL pro Zeile (`#`-Kommentare und Leerzeilen werden ignoriert).
- `-c, --concurrency`: Maximale parallele Tabs (Standard: `4`).
- `-t, --timeout`: Timeout pro URL in Sekunden (Standard: `15.0`).
- `--formats`: Kommagetrennte Formate `m3u8,mpd` (Standard: `m3u8,mpd`).
- `--all`: Bis zum Timeout alle passenden Manifeste sammeln statt beim ersten Treffer zu stoppen.
- `--no-autoplay`: Kein automatischer Play-Klick / `video.play()`.
- `--no-block-assets`: Bilder und Schriftarten nicht blockieren.
- `--json` / `--ndjson`: Strukturierte JSON-Ausgabe (`url`, `streams`, `error`).

## Einbindung in Python-Programme

Aus dem `MaLoader`-Projektroot (bei direkter Nutzung aus `tools/extractor/` stattdessen `from stream_detector import ...`):

Asynchron (empfohlen für viele URLs mit einem gemeinsamen Browser):

```python
import asyncio
from tools.extractor import StreamDetector

async def main() -> None:
    urls = [
        "https://example.com/video1",
        "https://example.com/video2",
    ]
    async with StreamDetector(concurrency=4, timeout=15.0) as detector:
        async for result in detector.iter_detect(urls):
            print(result.url, "->", result.stream)

asyncio.run(main())
```

Synchron für Einzelaufrufe:

```python
from tools.extractor import detect_stream_sync

res = detect_stream_sync("https://example.com/video")
print(res.stream)
```
