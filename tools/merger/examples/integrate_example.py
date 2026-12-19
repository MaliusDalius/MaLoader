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
        print("Neither MKVToolNix (mkvmerge) nor FFmpeg was found.")
        print(env.install_hints)
        return 1
    print(f"Active backend: {env.recommended_backend} ({env.os_name})")

    # 2. Configure the merger (accepts ISO 639-1, 639-2/B, 639-2/T, BCP-47, or names)
    config = MergeConfig(
        audio_languages=tuple(audio_languages),
        subtitle_languages=None,  # None = same languages as audio_languages
        backend="auto",           # Prefers mkvmerge, falls back to ffmpeg automatically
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
            print(f"\rProgress: {percent:5.1f}%", end="", flush=True)

        result = merger.merge(
            file_a,
            file_b,
            output_path,
            progress_callback=on_progress,
        )
        print(f"\nDone in {result.duration_seconds:.2f}s: {result.output_path}")
        if result.warnings:
            print("Warnings:")
            for warning in result.warnings:
                print(f"  - {warning}")
        return 0

    except ToolNotFoundError as exc:
        print(f"Missing system tool:\n{exc}", file=sys.stderr)
        return 1
    except NoMatchingTracksError as exc:
        print(f"No matching audio track found: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"Input validation failed: {exc}", file=sys.stderr)
        return 3
    except MkvMergerError as exc:
        print(f"Merge failed: {exc}", file=sys.stderr)
        return 4


def main() -> int:
    parser = argparse.ArgumentParser(description="Integration example for mkv_merger.")
    parser.add_argument("file_a", type=Path, help="First MKV file")
    parser.add_argument("file_b", type=Path, help="Second MKV file")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Target MKV file")
    parser.add_argument(
        "-a",
        "--audio-langs",
        nargs="+",
        default=["de", "en"],
        help="Desired languages in priority order",
    )
    parser.add_argument("--dry-run", action="store_true", help="Show plan only")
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
