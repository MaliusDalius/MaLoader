# mkv_merger

Ein plattformunabhängiges Python-Modul **ohne externe Python-Abhängigkeiten** (reine Standardbibliothek, Python 3.10+), das zwei MKV-Dateien verlustfrei (Stream Copy / Remux) zusammenführt und dabei automatisch:

- die **höchste Videoqualität** auswählt (effektive 16:9-Auflösung inkl. CinemaScope wie `1920x800`/`3840x1600`, Codec-Effizienz für AV1/HEVC/VP9/H.264, Bitrate, 10/12-Bit und HDR/Dolby Vision),
- die **besten Audiospuren** für die gewünschten Sprachen in Prioritätsreihenfolge auswählt (Lossless wie TrueHD/DTS-HD MA/FLAC vor E-AC-3/DTS/Opus vor AC-3/AAC, Kanäle, Bitrate, Abtastrate; Kommentare & Audiodeskription standardmäßig ausgeschlossen),
- passende **Untertitel** (Forced + Full, optional SDH, Fallback auf SDH falls keine normale Vollspur existiert) sowie **Kapitel** und **Anhänge/Fonts** (z. B. für ASS/SSA) intelligent übernimmt,
- fehlende Sprach-Tags optional über Spurtitel erkennt (Deutsch & Englisch, inkl. `forced`/`erzwungen`, `SDH`/`hörgeschädigte`, `commentary`/`kommentar`).

---

## Entscheidung: MKVToolNix installieren vs. mitliefern vs. automatisch herunterladen?

Für ein Projekt, das später **auf GitHub veröffentlicht** und **auf Windows, macOS und Linux** laufen soll, ist folgende Strategie am besten:

> **System-installierte Binaries + automatische Suche + Dual-Backend (`mkvmerge` mit automatischem `ffmpeg`-Fallback).**

### Warum?
| Option | Bewertung |
| :--- | :--- |
| **Binaries ins GitHub-Repo legen** | Schlecht: bläht das Repo auf, funktioniert nicht über OS/CPU-Architekturen hinweg, erzeugt Lizenz-/GPL-Pflichten (MKVToolNix ist GPLv2+) und veraltet schnell. |
| **Automatischer Download zur Laufzeit** | Riskant: scheitert offline, hinter Proxys/Firewalls oder bei Antivirenprogrammen, erfordert plattformabhängige Installer/Archiv-Logik und Prüfsummenpflege. |
| **System-Installation + Auto-Discovery + Fallback (gewählt)** | **Optimal**: kleines, sauberes GitHub-Repo, keine Lizenzprobleme, volle Sicherheit über Paketmanager (`winget`, `brew`, `apt`, `pacman`), funktioniert plattformübergreifend und liefert verständliche Installationshinweise, falls kein Tool vorhanden ist. |

### Wie `mkv_merger` externe Tools sucht
1. Explizit übergebene Pfade in `MergeConfig` (`mkvmerge_path`, `ffmpeg_path`, `ffprobe_path`)
2. Umgebungsvariablen: `MKVMERGE_PATH`, `FFMPEG_PATH`, `FFPROBE_PATH`
3. System-`PATH` (`shutil.which`)
4. Standard-Installationspfade auf **Windows** (`Program Files\MKVToolNix`, `Program Files (x86)\MKVToolNix`, `%LOCALAPPDATA%\Programs\MKVToolNix`, `ffmpeg\bin`), **macOS** (`/Applications/MKVToolNix*.app/Contents/MacOS`, `/opt/homebrew/bin`, `/usr/local/bin`) und **Linux** (`/usr/bin`, `/usr/local/bin`, `/snap/bin`)

Im Standardmodus `backend="auto"` wird **MKVToolNix (`mkvmerge`)** bevorzugt (beste Matroska-Unterstützung für Kapitel, Fonts, Flags). Ist `mkvmerge` nicht installiert, fällt das Modul automatisch auf **FFmpeg (`ffmpeg` + `ffprobe`)** zurück.

---

## Installation der externen Tools (für Endnutzer / README deines Hauptprogramms)

- **Windows:**
  ```powershell
  winget install MoritzBunkus.MKVToolNix   # empfohlen
  winget install Gyan.FFmpeg               # Alternative / Fallback
  ```
- **macOS:**
  ```bash
  brew install mkvtoolnix                  # empfohlen
  brew install ffmpeg                      # Alternative / Fallback
  ```
- **Linux:**
  ```bash
  sudo apt install mkvtoolnix              # Debian/Ubuntu (oder: ffmpeg)
  sudo pacman -S mkvtoolnix-cli            # Arch Linux (oder: ffmpeg)
  sudo dnf install mkvtoolnix              # Fedora (oder: ffmpeg)
  ```

Umgebung prüfen:
```bash
python -m mkv_merger --check-env
```

---

## Integration in dein Python-Hauptprogramm

Du hast zwei einfache Möglichkeiten:

### Option A: Ordner direkt in dein Hauptprogramm kopieren (am einfachsten)
1. Kopiere nur den Ordner `mkv_merger/` in dein Projekt (z. B. `dein_projekt/mkv_merger/`).
2. Da `mkv_merger` **keine externen pip-Abhängigkeiten** hat, musst du nichts weiter in `requirements.txt` eintragen.
3. Importiere es direkt in deinem Code:

```python
from mkv_merger import MergeConfig, MkvMerger, check_environment, merge_mkv
```

### Option B: Als installierbares Paket (sauber für größere GitHub-Repos)
Aus diesem Verzeichnis heraus installieren:
```bash
pip install -e .
```
Oder als Git-Submodule / Abhängigkeit in der `pyproject.toml` deines Hauptprogramms einbinden.

---

## Verwendungsbeispiele

### 1. Kurzform (`merge_mkv`)
```python
from mkv_merger import merge_mkv

result = merge_mkv(
    "version_a.mkv",
    "version_b.mkv",
    "output.mkv",
    audio_languages=["de", "en"],  # akzeptiert auch "ger", "deu", "de-DE", "deutsch", "*"
    overwrite=True,
)
print(result.plan.summary())
```

### 2. Vollständige Kontrolle mit Vorschau & Fortschritt (`MkvMerger`)
```python
from mkv_merger import (
    MergeConfig,
    MkvMerger,
    MkvMergerError,
    ToolNotFoundError,
    check_environment,
)

# 1) Beim Programmstart prüfen, ob mkvmerge oder ffmpeg vorhanden ist
env = check_environment()
if env.recommended_backend is None:
    print(env.install_hints)
    raise SystemExit(1)

# 2) Konfigurieren
config = MergeConfig(
    audio_languages=("deu", "eng"),
    subtitle_languages=None,       # None = gleiche Sprachen wie audio_languages; () = keine Untertitel
    backend="auto",                # "auto" | "mkvmerge" | "ffmpeg"
    keep_all_matching_audio=False, # True = alle passenden Spuren pro Sprache behalten
    include_forced_subtitles=True,
    include_sdh_subtitles=False,   # fällt automatisch auf SDH zurück, wenn keine Full-Spur existiert
    include_commentary=False,
    prefer_hdr=True,
    infer_language_from_title=True,
    fallback_to_best_audio=True,
    keep_chapters=True,
    keep_attachments=True,
    max_duration_diff_seconds=5.0,
    on_duration_mismatch="warn",   # "warn" | "error" | "ignore"
    overwrite=False,
)

merger = MkvMerger(config)

try:
    # 3) Plan vorab inspizieren (ohne Dateien zu verändern)
    plan = merger.plan("file_a.mkv", "file_b.mkv")
    print(plan.summary())

    # 4) Zusammenführen mit Fortschritts-Callback (0.0 .. 100.0)
    result = merger.merge(
        "file_a.mkv",
        "file_b.mkv",
        "merged.mkv",
        progress_callback=lambda pct: print(f"\r{pct:5.1f}%", end="", flush=True),
    )
    print(f"\nFertig in {result.duration_seconds:.2f}s -> {result.output_path}")
except ToolNotFoundError as exc:
    print(exc)
except MkvMergerError as exc:
    print(f"Merge fehlgeschlagen: {exc}")
```

Ein vollständiges Beispiel findest du in [examples/integrate_example.py](examples/integrate_example.py).

---

## Kommandozeile (CLI)

```bash
# Prüfen, welche Tools gefunden wurden
python -m mkv_merger --check-env

# Vorschau (Dry Run) ohne Datei zu schreiben
python -m mkv_merger film_a.mkv film_b.mkv -a de en --dry-run

# Zusammenführen (Audio: Deutsch + Englisch, Untertitel: automatisch gleich)
python -m mkv_merger film_a.mkv film_b.mkv -o film_merged.mkv -a de en --overwrite

# Alle Sprachen behalten, keine Untertitel
python -m mkv_merger film_a.mkv film_b.mkv -o film_merged.mkv -a "*" -s
```

---

## Tests ausführen

```bash
python -m unittest discover -s tests -v
```
