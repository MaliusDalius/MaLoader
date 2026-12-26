# mkv_merger

Cross-platform, zero-dependency Python library (standard library only, Python 3.10+) that losslessly merges two MKV files (stream copy / remux) while selecting:

- **Highest video quality** (effective resolution incl. cropped/CinemaScope, codec efficiency for AV1/HEVC/VP9/H.264, bitrate, 10/12-bit, HDR/Dolby Vision).
- **Best audio tracks** for requested languages in priority order (lossless TrueHD/DTS-HD MA/FLAC over lossy, channels, bitrate, sample rate; commentary/AD excluded by default).
- **Matching subtitles** (forced + full, optional SDH, automatic SDH fallback when no full track exists), **chapters**, and **attachments/fonts**.
- **Language inference** from track titles when container language tags are missing.

## External Tools & Discovery

Uses system-installed binaries with automatic discovery and dual backends (`mkvmerge` preferred, automatic `ffmpeg` + `ffprobe` fallback).

Search order:
1. Explicit paths in `MergeConfig` (`mkvmerge_path`, `ffmpeg_path`, `ffprobe_path`)
2. Environment variables (`MKVMERGE_PATH`, `FFMPEG_PATH`, `FFPROBE_PATH`)
3. System `PATH`
4. Standard OS installation paths on Windows, macOS, and Linux

Install:

```powershell
# Windows
winget install MoritzBunkus.MKVToolNix   # recommended
winget install Gyan.FFmpeg               # fallback
```

```bash
# macOS
brew install mkvtoolnix                  # recommended
brew install ffmpeg                      # fallback

# Linux
sudo apt install mkvtoolnix              # Debian/Ubuntu (or ffmpeg)
sudo pacman -S mkvtoolnix-cli            # Arch Linux (or ffmpeg)
sudo dnf install mkvtoolnix              # Fedora (or ffmpeg)
```

Check environment:

```bash
python -m mkv_merger --check-env
```

## Python API

Quick helper:

```python
from mkv_merger import merge_mkv

result = merge_mkv(
    "version_a.mkv",
    "version_b.mkv",
    "output.mkv",
    audio_languages=["de", "en"],  # accepts ISO 639-1/2, BCP-47, names, or "*"
    overwrite=True,
)
print(result.plan.summary())
```

Full control with preview and progress callback:

```python
from mkv_merger import MergeConfig, MkvMerger, check_environment

env = check_environment()
if env.recommended_backend is None:
    print(env.install_hints)
    raise SystemExit(1)

config = MergeConfig(
    audio_languages=("deu", "eng"),
    subtitle_languages=None,  # None mirrors audio_languages; () disables subtitles
    backend="auto",           # "auto" | "mkvmerge" | "ffmpeg"
    include_forced_subtitles=True,
    include_sdh_subtitles=False,
    include_commentary=False,
    prefer_hdr=True,
    on_duration_mismatch="warn",
    overwrite=True,
)

merger = MkvMerger(config)
plan = merger.plan("file_a.mkv", "file_b.mkv")
print(plan.summary())

result = merger.merge(
    "file_a.mkv",
    "file_b.mkv",
    "merged.mkv",
    progress_callback=lambda pct: print(f"\r{pct:5.1f}%", end="", flush=True),
)
print(f"\nDone in {result.duration_seconds:.2f}s -> {result.output_path}")
```

See [examples/integrate_example.py](examples/integrate_example.py) for a complete example.

## CLI

Run from `tools/merger/` (or install the package with `pip install -e tools/merger`):

```bash
python -m mkv_merger --check-env
python -m mkv_merger movie_a.mkv movie_b.mkv -a de en --dry-run
python -m mkv_merger movie_a.mkv movie_b.mkv -o merged.mkv -a de en --overwrite
python -m mkv_merger movie_a.mkv movie_b.mkv -o merged.mkv -a "*" -s
```

## Tests

```bash
cd tools/merger
python -m unittest discover -s tests -v
```
