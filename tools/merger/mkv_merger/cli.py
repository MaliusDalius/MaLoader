"""Command-line interface for mkv_merger."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from .exceptions import MkvMergerError
from .merger import MkvMerger
from .models import MergeConfig
from .tools import check_environment


def _format_env_status() -> str:
    env = check_environment()
    lines = [
        f"OS: {env.os_name}",
        f"Recommended backend: {env.recommended_backend or 'NONE'}",
        f"  mkvmerge: {env.paths.mkvmerge or 'not found'}"
        + (f" ({env.paths.mkvmerge_version})" if env.paths.mkvmerge_version else ""),
        f"  ffmpeg:   {env.paths.ffmpeg or 'not found'}"
        + (f" ({env.paths.ffmpeg_version})" if env.paths.ffmpeg_version else ""),
        f"  ffprobe:  {env.paths.ffprobe or 'not found'}"
        + (f" ({env.paths.ffprobe_version})" if env.paths.ffprobe_version else ""),
    ]
    if env.recommended_backend is None:
        lines.append("")
        lines.append(env.install_hints)
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mkv-merger",
        description="Merge two MKV files keeping the highest-quality video, audio, and subtitle tracks.",
    )
    parser.add_argument(
        "file_a",
        nargs="?",
        help="Path to the first MKV file.",
    )
    parser.add_argument(
        "file_b",
        nargs="?",
        help="Path to the second MKV file.",
    )
    parser.add_argument(
        "-o",
        "--output",
        help="Output MKV file path (required unless --dry-run or --check-env).",
    )
    parser.add_argument(
        "-a",
        "--audio-langs",
        nargs="+",
        default=["deu", "eng"],
        help="Audio languages in priority order (e.g. de en, ger eng, or * for all).",
    )
    parser.add_argument(
        "-s",
        "--subtitle-langs",
        nargs="*",
        default=None,
        help="Subtitle languages in priority order. Omit to mirror --audio-langs; pass empty -s for none.",
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "mkvmerge", "ffmpeg"),
        default="auto",
        help="Muxing backend to use (default: auto, prefers mkvmerge and falls back to ffmpeg).",
    )
    parser.add_argument(
        "--keep-all-audio",
        action="store_true",
        help="Keep all matching audio tracks per language instead of only the best one.",
    )
    parser.add_argument(
        "--include-sdh",
        action="store_true",
        help="Include SDH/hearing-impaired subtitles in addition to full subtitles.",
    )
    parser.add_argument(
        "--no-forced",
        action="store_true",
        help="Do not automatically include forced subtitles.",
    )
    parser.add_argument(
        "--include-commentary",
        action="store_true",
        help="Allow commentary and audio-description tracks.",
    )
    parser.add_argument(
        "--no-prefer-hdr",
        action="store_true",
        help="Do not give a scoring bonus to HDR/Dolby Vision video tracks.",
    )
    parser.add_argument(
        "--on-duration-mismatch",
        choices=("warn", "error", "ignore"),
        default="warn",
        help="How to handle duration differences between the two inputs.",
    )
    parser.add_argument(
        "--max-duration-diff",
        type=float,
        default=5.0,
        help="Maximum allowed duration difference in seconds before warning/error (default: 5.0).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite output file if it already exists.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the merge plan without executing the merge.",
    )
    parser.add_argument(
        "--check-env",
        action="store_true",
        help="Check installed external tools (mkvmerge, ffmpeg, ffprobe) and exit.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check_env:
        print(_format_env_status())
        env = check_environment()
        return 0 if env.recommended_backend is not None else 1

    if not args.file_a or not args.file_b:
        parser.error("file_a and file_b are required unless --check-env is used.")
    if not args.dry_run and not args.output:
        parser.error("-o/--output is required unless --dry-run is used.")

    sub_langs = None if args.subtitle_langs is None else tuple(args.subtitle_langs)
    config = MergeConfig(
        audio_languages=tuple(args.audio_langs),
        subtitle_languages=sub_langs,
        backend=args.backend,
        keep_all_matching_audio=args.keep_all_audio,
        include_forced_subtitles=not args.no_forced,
        include_sdh_subtitles=args.include_sdh,
        include_commentary=args.include_commentary,
        prefer_hdr=not args.no_prefer_hdr,
        max_duration_diff_seconds=args.max_duration_diff,
        on_duration_mismatch=args.on_duration_mismatch,
        overwrite=args.overwrite,
    )

    merger = MkvMerger(config)
    try:
        if args.dry_run:
            plan = merger.plan(args.file_a, args.file_b)
            print(plan.summary())
            return 0

        def _print_progress(pct: float) -> None:
            print(f"\rProgress: {pct:5.1f}%", end="", flush=True)

        result = merger.merge(
            args.file_a,
            args.file_b,
            args.output,
            progress_callback=_print_progress,
        )
        print()
        print(result.plan.summary())
        print(
            f"Done in {result.duration_seconds:.2f}s -> {result.output_path} "
            f"({result.output_size_bytes / (1024 * 1024):.2f} MiB)"
        )
        return 0
    except (MkvMergerError, FileExistsError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
