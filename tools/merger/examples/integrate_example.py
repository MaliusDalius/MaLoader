"""Example showing how to embed mkv_merger into a host Python application."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Only needed when running this script directly without installing mkv_merger
if __package__ in (None, ""):
    _repo_root = str(Path(__file__).resolve().parent.parent)
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)

from mkv_merger import (
    MergeConfig,
    MkvMerger,
    MkvMergerError,
    NoMatchingTracksError,
    ToolNotFoundError,
    ValidationError,
    check_environment,
)


def run_host_integration(
    file_a: Path,
    file_b: Path,
    output_path: Path,
    *,
    audio_languages: list[str],
    dry_run: bool = False,
) -> int:
    # 1. Optional preflight check at startup of your main program
    env = check_environment()
    if env.recommended_backend is None:
        print("Es wurde weder MKVToolNix (mkvmerge) noch FFmpeg gefunden.")
        print(env.install_hints)
        return 1
    print(f"Aktives Backend: {env.recommended_backend} ({env.os_name})")

    # 2. Configure the merger (accepts ISO 639-1, 639-2/B, 639-2/T, BCP-47, or names)
    config = MergeConfig(
        audio_languages=tuple(audio_languages),
        subtitle_languages=None,  # None = gleiche Sprachen wie audio_languages
        backend="auto",           # Bevorzugt mkvmerge, fällt automatisch auf ffmpeg zurück
        include_forced_subtitles=True,
        include_sdh_subtitles=False,
        include_commentary=False,
        prefer_hdr=True,
        on_duration_mismatch="warn",
        overwrite=True,
    )
    merger = MkvMerger(config)

    try:
        # 3. Preview the merge plan (e.g. for logging or user confirmation)
        plan = merger.plan(file_a, file_b)
        print(plan.summary())

        if dry_run:
            return 0

        # 4. Execute lossless merge with progress callback
        def on_progress(percent: float) -> None:
            print(f"\rFortschritt: {percent:5.1f}%", end="", flush=True)

        result = merger.merge(
            file_a,
            file_b,
            output_path,
            progress_callback=on_progress,
        )
        print(f"\nFertig in {result.duration_seconds:.2f}s: {result.output_path}")
        if result.warnings:
            print("Hinweise:")
            for warning in result.warnings:
                print(f"  - {warning}")
        return 0

    except ToolNotFoundError as exc:
        print(f"Fehlendes System-Tool:\n{exc}", file=sys.stderr)
        return 1
    except NoMatchingTracksError as exc:
        print(f"Keine passende Audiospur gefunden: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"Eingabeprüfung fehlgeschlagen: {exc}", file=sys.stderr)
        return 3
    except MkvMergerError as exc:
        print(f"Fehler beim Mergen: {exc}", file=sys.stderr)
        return 4


def main() -> int:
    parser = argparse.ArgumentParser(description="Beispiel-Integration für mkv_merger.")
    parser.add_argument("file_a", type=Path, help="Erste MKV-Datei")
    parser.add_argument("file_b", type=Path, help="Zweite MKV-Datei")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Ziel-MKV-Datei")
    parser.add_argument(
        "-a",
        "--audio-langs",
        nargs="+",
        default=["de", "en"],
        help="Gewünschte Sprachen in Prioritätsreihenfolge",
    )
    parser.add_argument("--dry-run", action="store_true", help="Nur Plan anzeigen")
    args = parser.parse_args()
    return run_host_integration(
        args.file_a,
        args.file_b,
        args.output,
        audio_languages=args.audio_langs,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    raise SystemExit(main())
