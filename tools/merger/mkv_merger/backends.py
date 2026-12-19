"""Muxing backends for MKVToolNix (mkvmerge) and FFmpeg."""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from .exceptions import MergeError
from .models import (
    MergePlan,
    MergeResult,
    PlannedTrack,
    SourceSlot,
    ToolPaths,
    TrackType,
)
from .tools import parse_mkvmerge_major_version

ProgressCallback = Callable[[float], None]

_MKVMERGE_GUI_PROGRESS_RE = re.compile(r"#GUI#progress\s+(\d{1,3})%")
_MKVMERGE_TEXT_PROGRESS_RE = re.compile(r"Progress:\s*(\d{1,3})%")
_FFMPEG_OUT_TIME_US_RE = re.compile(r"^out_time_us=(\d+)")


def parse_mkvmerge_progress(line: str) -> float | None:
    """Parse a progress percentage (0.0..100.0) from an mkvmerge output line."""
    match = _MKVMERGE_GUI_PROGRESS_RE.search(line)
    if match:
        return min(100.0, float(int(match.group(1))))
    match = _MKVMERGE_TEXT_PROGRESS_RE.search(line)
    if match:
        return min(100.0, float(int(match.group(1))))
    return None


def parse_ffmpeg_progress(line: str, total_duration_seconds: float | None) -> float | None:
    """Parse a progress percentage (0.0..100.0) from an ffmpeg -progress line."""
    if not total_duration_seconds or total_duration_seconds <= 0:
        return None
    stripped = line.strip()
    if stripped == "progress=end":
        return 100.0
    match = _FFMPEG_OUT_TIME_US_RE.match(stripped)
    if not match:
        return None
    out_seconds = int(match.group(1)) / 1_000_000.0
    return min(100.0, max(0.0, (out_seconds / total_duration_seconds) * 100.0))


def _all_planned_tracks(plan: MergePlan) -> list[PlannedTrack]:
    return [plan.video_track, *plan.audio_tracks, *plan.subtitle_tracks]


def _used_slots_in_order(plan: MergePlan) -> list[SourceSlot]:
    used: list[SourceSlot] = []
    for pt in _all_planned_tracks(plan):
        if pt.track.source_slot not in used:
            used.append(pt.track.source_slot)
    if plan.chapters_source is not None and plan.chapters_source not in used:
        used.append(plan.chapters_source)
    for slot in plan.attachment_sources:
        if slot not in used:
            used.append(slot)
    return used


def _temp_output_path(output_path: Path) -> Path:
    return output_path.parent / f".{output_path.stem}.tmp.{os.getpid()}.mkv"


def _run_with_progress(
    command: list[str],
    line_parser: Callable[[str], float | None],
    *,
    progress_callback: ProgressCallback | None,
    accepted_returncodes: tuple[int, ...],
) -> tuple[int, list[str]]:
    """Run a subprocess, stream stdout for progress updates, and collect output lines."""
    collected: list[str] = []
    last_reported = -1.0
    try:
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        raise MergeError(
            f"Failed to start muxing command '{command[0]}': {exc}",
            command=command,
        ) from exc

    assert proc.stdout is not None
    try:
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            if line:
                collected.append(line)
            if progress_callback is not None:
                pct = line_parser(line)
                if pct is not None and pct != last_reported:
                    last_reported = pct
                    progress_callback(pct)
        returncode = proc.wait()
    except Exception:
        proc.kill()
        proc.wait()
        raise
    finally:
        proc.stdout.close()

    if returncode not in accepted_returncodes:
        tail = "\n".join(collected[-25:])
        raise MergeError(
            f"Muxing failed with exit code {returncode}:\n{tail}",
            returncode=returncode,
            stderr=tail,
            command=command,
        )

    if progress_callback is not None and last_reported < 100.0:
        progress_callback(100.0)

    return returncode, collected


class MkvmergeBackend:
    """Primary muxing backend using MKVToolNix `mkvmerge`."""

    name = "mkvmerge"

    def __init__(self, mkvmerge_path: Path, version: str | None = None) -> None:
        self.mkvmerge_path = Path(mkvmerge_path)
        self.version = version
        self.major_version = parse_mkvmerge_major_version(version)

    @property
    def _uses_modern_flags(self) -> bool:
        # mkvmerge 64+ uses --default-track-flag and --forced-display-flag
        if self.major_version is None:
            return True
        return self.major_version >= 64

    def build_command(self, plan: MergePlan, output_path: Path) -> list[str]:
        """Build the exact mkvmerge command line with per-input options before each file."""
        cmd: list[str] = [str(self.mkvmerge_path), "--gui-mode", "-o", str(output_path)]
        all_tracks = _all_planned_tracks(plan)
        used_slots = _used_slots_in_order(plan)
        slot_to_input_idx = {slot: idx for idx, slot in enumerate(used_slots)}
        media_by_slot = {
            SourceSlot.FILE_A: plan.media_a,
            SourceSlot.FILE_B: plan.media_b,
        }

        default_flag = "--default-track-flag" if self._uses_modern_flags else "--default-track"
        forced_flag = "--forced-display-flag" if self._uses_modern_flags else "--forced-track"

        for slot in used_slots:
            media = media_by_slot[slot]
            slot_tracks = [pt for pt in all_tracks if pt.track.source_slot == slot]

            v_ids = [str(pt.track.track_id) for pt in slot_tracks if pt.track.track_type == TrackType.VIDEO]
            a_ids = [str(pt.track.track_id) for pt in slot_tracks if pt.track.track_type == TrackType.AUDIO]
            s_ids = [str(pt.track.track_id) for pt in slot_tracks if pt.track.track_type == TrackType.SUBTITLE]

            cmd.extend(["--video-tracks", ",".join(v_ids)] if v_ids else ["--no-video"])
            cmd.extend(["--audio-tracks", ",".join(a_ids)] if a_ids else ["--no-audio"])
            cmd.extend(["--subtitle-tracks", ",".join(s_ids)] if s_ids else ["--no-subtitles"])

            if plan.chapters_source != slot:
                cmd.append("--no-chapters")
            if slot not in plan.attachment_sources:
                cmd.append("--no-attachments")

            for pt in slot_tracks:
                tid = pt.track.track_id
                cmd.extend([default_flag, f"{tid}:{'yes' if pt.set_default else 'no'}"])
                if pt.track.track_type == TrackType.SUBTITLE:
                    cmd.extend([forced_flag, f"{tid}:{'yes' if pt.set_forced else 'no'}"])
                if pt.track.language_inferred and pt.track.language != "und":
                    cmd.extend(["--language", f"{tid}:{pt.track.language}"])

            cmd.append(str(media.path))

        track_order = [
            f"{slot_to_input_idx[pt.track.source_slot]}:{pt.track.track_id}"
            for pt in all_tracks
        ]
        cmd.extend(["--track-order", ",".join(track_order)])
        return cmd

    def execute(
        self,
        plan: MergePlan,
        output_path: Path,
        *,
        overwrite: bool = False,
        progress_callback: ProgressCallback | None = None,
    ) -> MergeResult:
        output_path = Path(output_path)
        if output_path.exists() and not overwrite:
            raise FileExistsError(f"Output file already exists: {output_path}")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = _temp_output_path(output_path)
        cmd = self.build_command(plan, tmp_path)

        start = time.monotonic()
        try:
            returncode, lines = _run_with_progress(
                cmd,
                parse_mkvmerge_progress,
                progress_callback=progress_callback,
                accepted_returncodes=(0, 1),
            )
            os.replace(tmp_path, output_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

        elapsed = time.monotonic() - start
        warnings = list(plan.warnings)
        if returncode == 1:
            for line in lines:
                if line.startswith("#GUI#warning") or line.lower().startswith("warning:"):
                    warnings.append(line.replace("#GUI#warning ", "", 1).strip())

        return MergeResult(
            output_path=output_path,
            backend=self.name,
            plan=plan,
            command=cmd,
            duration_seconds=elapsed,
            output_size_bytes=output_path.stat().st_size,
            warnings=warnings,
        )


class FfmpegBackend:
    """Cross-platform fallback muxing backend using `ffmpeg` stream copy."""

    name = "ffmpeg"

    def __init__(self, ffmpeg_path: Path) -> None:
        self.ffmpeg_path = Path(ffmpeg_path)

    def build_command(self, plan: MergePlan, output_path: Path) -> list[str]:
        """Build the exact lossless ffmpeg remux command line."""
        used_slots = _used_slots_in_order(plan)
        slot_to_input_idx = {slot: idx for idx, slot in enumerate(used_slots)}
        media_by_slot = {
            SourceSlot.FILE_A: plan.media_a,
            SourceSlot.FILE_B: plan.media_b,
        }

        cmd: list[str] = [
            str(self.ffmpeg_path),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-progress",
            "pipe:1",
            "-nostats",
        ]

        for slot in used_slots:
            cmd.extend(["-i", str(media_by_slot[slot].path)])

        # Map video, audio, subtitles in exact planned order
        v_in = slot_to_input_idx[plan.video_track.track.source_slot]
        cmd.extend(["-map", f"{v_in}:{plan.video_track.track.track_id}"])

        for pt in plan.audio_tracks:
            a_in = slot_to_input_idx[pt.track.source_slot]
            cmd.extend(["-map", f"{a_in}:{pt.track.track_id}"])

        for pt in plan.subtitle_tracks:
            s_in = slot_to_input_idx[pt.track.source_slot]
            cmd.extend(["-map", f"{s_in}:{pt.track.track_id}"])

        for slot in plan.attachment_sources:
            cmd.extend(["-map", f"{slot_to_input_idx[slot]}:t?"])

        if plan.chapters_source is not None:
            cmd.extend(["-map_chapters", str(slot_to_input_idx[plan.chapters_source])])
        else:
            cmd.extend(["-map_chapters", "-1"])

        cmd.extend(["-c", "copy", "-max_interleave_delta", "0"])

        # Dispositions and inferred language metadata
        cmd.extend(["-disposition:v:0", "default" if plan.video_track.set_default else "0"])

        for idx, pt in enumerate(plan.audio_tracks):
            cmd.extend([f"-disposition:a:{idx}", "default" if pt.set_default else "0"])
            if pt.track.language_inferred and pt.track.language != "und":
                cmd.extend([f"-metadata:s:a:{idx}", f"language={pt.track.language}"])

        for idx, pt in enumerate(plan.subtitle_tracks):
            flags: list[str] = []
            if pt.set_default:
                flags.append("default")
            if pt.set_forced:
                flags.append("forced")
            disp = "+".join(flags) if flags else "0"
            cmd.extend([f"-disposition:s:{idx}", disp])
            if pt.track.language_inferred and pt.track.language != "und":
                cmd.extend([f"-metadata:s:s:{idx}", f"language={pt.track.language}"])

        cmd.extend(["-f", "matroska", str(output_path)])
        return cmd

    def execute(
        self,
        plan: MergePlan,
        output_path: Path,
        *,
        overwrite: bool = False,
        progress_callback: ProgressCallback | None = None,
    ) -> MergeResult:
        output_path = Path(output_path)
        if output_path.exists() and not overwrite:
            raise FileExistsError(f"Output file already exists: {output_path}")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = _temp_output_path(output_path)
        cmd = self.build_command(plan, tmp_path)

        total_dur = plan.video_track.track.duration_seconds
        if total_dur is None:
            total_dur = plan.media_a.duration_seconds or plan.media_b.duration_seconds

        start = time.monotonic()
        try:
            _run_with_progress(
                cmd,
                lambda line: parse_ffmpeg_progress(line, total_dur),
                progress_callback=progress_callback,
                accepted_returncodes=(0,),
            )
            os.replace(tmp_path, output_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

        elapsed = time.monotonic() - start
        return MergeResult(
            output_path=output_path,
            backend=self.name,
            plan=plan,
            command=cmd,
            duration_seconds=elapsed,
            output_size_bytes=output_path.stat().st_size,
            warnings=list(plan.warnings),
        )


def create_backend(backend_name: str, tool_paths: ToolPaths) -> MkvmergeBackend | FfmpegBackend:
    """Instantiate the selected muxing backend."""
    if backend_name == "mkvmerge":
        if tool_paths.mkvmerge is None:
            raise MergeError("mkvmerge path is not available.")
        return MkvmergeBackend(tool_paths.mkvmerge, version=tool_paths.mkvmerge_version)
    if backend_name == "ffmpeg":
        if tool_paths.ffmpeg is None:
            raise MergeError("ffmpeg path is not available.")
        return FfmpegBackend(tool_paths.ffmpeg)
    raise MergeError(f"Unsupported backend: {backend_name}")
