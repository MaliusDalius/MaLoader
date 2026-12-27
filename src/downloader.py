"""Download streams into language-tagged MKV files via yt-dlp with FFmpeg fallback."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from i18n import AppError, AppValueError, t
from tools.merger.mkv_merger.tools import find_tool

from .config import DEFAULT_USER_AGENT, AppConfig

DownloadProgressCallback = Callable[[float, str], None]

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_OUT_TIME_US_RE = re.compile(r"^out_time_us=(\d+)")
_FFMPEG_SPEED_RE = re.compile(r"^speed=\s*(\S+)")

_CLI_PROGRESS_PREFIX = "MA_PROGRESS|"
_CLI_FILEPATH_PREFIX = "MA_FILEPATH:"
_CLI_PROGRESS_TEMPLATE = (
    "download:MA_PROGRESS|"
    "%(progress._percent_str)s|"
    "%(progress._speed_str)s|"
    "%(progress._eta_str)s|"
    "%(progress.fragment_index)s|"
    "%(progress.fragment_count)s"
)

_UNKNOWN_MARKERS = frozenset({"", "n/a", "na", "unknown", "none"})


class _SilentYtdlpLogger:
    """No-op logger suppressing raw yt-dlp console spam while keeping progress_hooks."""

    def debug(self, _msg: str) -> None:
        return None

    def info(self, _msg: str) -> None:
        return None

    def warning(self, _msg: str) -> None:
        return None

    def error(self, _msg: str) -> None:
        return None


@dataclass(frozen=True)
class DownloaderStatus:
    """Availability report for yt-dlp (Python/CLI) and FFmpeg fallback."""

    available_backend: str | None
    yt_dlp_python: bool
    yt_dlp_cli: Path | None
    ffmpeg_path: Path | None


def detect_downloader_status() -> DownloaderStatus:
    """Inspect whether yt-dlp (Python package or CLI) and FFmpeg are available."""
    yt_dlp_python = False
    try:
        import yt_dlp  # noqa: F401

        yt_dlp_python = True
    except ImportError:
        yt_dlp_python = False

    cli_raw = shutil.which("yt-dlp")
    yt_dlp_cli = Path(cli_raw).resolve() if cli_raw else None
    ffmpeg_path = find_tool("ffmpeg")

    if yt_dlp_python:
        available = "yt-dlp (Python API)"
    elif yt_dlp_cli is not None:
        available = "yt-dlp (CLI)"
    elif ffmpeg_path is not None:
        available = "ffmpeg (Fallback)"
    else:
        available = None

    return DownloaderStatus(
        available_backend=available,
        yt_dlp_python=yt_dlp_python,
        yt_dlp_cli=yt_dlp_cli,
        ffmpeg_path=ffmpeg_path,
    )


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text).strip()


def _format_speed(speed_bps: Any) -> str:
    if isinstance(speed_bps, bool) or not isinstance(speed_bps, (int, float)):
        return ""
    if not math.isfinite(speed_bps) or speed_bps <= 0:
        return ""
    if speed_bps >= 1024 * 1024:
        return f"{speed_bps / (1024 * 1024):.1f} MiB/s"
    if speed_bps >= 1024:
        return f"{speed_bps / 1024:.0f} KiB/s"
    return f"{speed_bps:.0f} B/s"


def _format_eta(eta_seconds: Any) -> str:
    if isinstance(eta_seconds, bool) or not isinstance(eta_seconds, (int, float)):
        return ""
    if not math.isfinite(eta_seconds) or eta_seconds < 0:
        return ""
    total = int(round(eta_seconds))
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _format_elapsed(seconds: float) -> str:
    return _format_eta(seconds)


def _parse_percent_str(raw: str | None) -> float | None:
    if not raw:
        return None
    cleaned = _strip_ansi(raw).replace("%", "").strip()
    if cleaned.lower() in _UNKNOWN_MARKERS:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return max(0.0, min(100.0, val))


def _parse_positive_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


def extract_yt_dlp_progress(data: dict[str, Any], *, lang: str = "en") -> tuple[float | None, str]:
    """Extract ``(percent, detail_message)`` from a yt-dlp progress hook dict."""
    status = str(data.get("status") or "").lower()
    if status == "finished":
        return 100.0, t("pipeline.msg.download_complete", lang=lang)
    if status != "downloading":
        return None, ""

    percent: float | None = None
    downloaded = data.get("downloaded_bytes")
    total = data.get("total_bytes") or data.get("total_bytes_estimate")
    if (
        isinstance(downloaded, (int, float))
        and not isinstance(downloaded, bool)
        and isinstance(total, (int, float))
        and not isinstance(total, bool)
        and total > 0
    ):
        percent = max(0.0, min(100.0, (float(downloaded) / float(total)) * 100.0))

    frag_idx = _parse_positive_int(data.get("fragment_index"))
    frag_cnt = _parse_positive_int(data.get("fragment_count"))
    if percent is None and frag_idx is not None and frag_cnt is not None:
        percent = max(0.0, min(100.0, (frag_idx / frag_cnt) * 100.0))

    if percent is None:
        percent = _parse_percent_str(
            str(data.get("_percent_str")) if data.get("_percent_str") is not None else None
        )

    parts: list[str] = []
    if percent is not None:
        parts.append(f"{percent:.1f} %")
    if frag_idx is not None and frag_cnt is not None:
        parts.append(f"Frag. {frag_idx}/{frag_cnt}")

    speed_text = _format_speed(data.get("speed"))
    if not speed_text and data.get("_speed_str") is not None:
        raw_speed = _strip_ansi(str(data.get("_speed_str")))
        if raw_speed.lower() not in _UNKNOWN_MARKERS:
            speed_text = raw_speed
    if speed_text:
        parts.append(speed_text)

    eta_text = _format_eta(data.get("eta"))
    if not eta_text and data.get("_eta_str") is not None:
        raw_eta = _strip_ansi(str(data.get("_eta_str")))
        if raw_eta.lower() not in _UNKNOWN_MARKERS:
            eta_text = raw_eta
    if eta_text:
        parts.append(f"ETA {eta_text}")

    return percent, " · ".join(parts)


class _ProgressThrottle:
    """Rate-limit noisy download callbacks while always delivering key milestones."""

    def __init__(
        self,
        callback: DownloadProgressCallback | None,
        *,
        min_delta: float = 0.5,
        min_interval: float = 0.25,
    ) -> None:
        self._callback = callback
        self._min_delta = min_delta
        self._min_interval = min_interval
        self._last_pct = -1.0
        self._last_ts = 0.0

    def emit(self, pct: float | None, detail: str, *, force: bool = False) -> None:
        if self._callback is None or pct is None:
            return
        clamped = max(0.0, min(100.0, float(pct)))
        now = time.monotonic()
        if (
            force
            or self._last_pct < 0.0
            or clamped >= 100.0
            or abs(clamped - self._last_pct) >= self._min_delta
            or (now - self._last_ts) >= self._min_interval
        ):
            self._last_pct = clamped
            self._last_ts = now
            self._callback(clamped, detail)


def _format_cmd_error(completed: subprocess.CompletedProcess[str]) -> str:
    raw = (completed.stderr or completed.stdout or "").strip()
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    return lines[-1] if lines else "Unknown error"


def remux_and_tag_mkv(
    input_path: Path,
    output_path: Path,
    *,
    ffmpeg_path: Path,
    audio_language: str | None = None,
    audio_title: str | None = None,
    subtitle_language: str | None = None,
) -> Path:
    """Remux a media file into MKV with canonical stream language metadata."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.parent / f".{output_path.stem}.tag.{os.getpid()}.mkv"

    cmd: list[str] = [
        str(ffmpeg_path),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(input_path),
        "-map",
        "0",
        "-c",
        "copy",
    ]
    if audio_language:
        cmd.extend(["-metadata:s:a:0", f"language={audio_language}"])
    if audio_title:
        cmd.extend(["-metadata:s:a:0", f"title={audio_title}"])
    if subtitle_language:
        cmd.extend(["-metadata:s:s:0", f"language={subtitle_language}"])

    cmd.extend(["-f", "matroska", str(tmp_path)])
    completed = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        tmp_path.unlink(missing_ok=True)
        detail = _format_cmd_error(completed)
        raise AppError(
            "errors.downloader.tagging_failed",
            f"FFmpeg tagging failed (exit code {completed.returncode}): {detail}",
            {"code": completed.returncode, "detail": detail},
            http_status=500,
            error_type="download_error",
        )

    os.replace(tmp_path, output_path)
    return output_path


def _parse_cli_progress_line(line: str) -> tuple[float | None, str]:
    payload = line[len(_CLI_PROGRESS_PREFIX) :]
    fields = payload.split("|")
    while len(fields) < 5:
        fields.append("")
    raw_pct, raw_speed, raw_eta, raw_frag_idx, raw_frag_cnt = fields[:5]

    pct = _parse_percent_str(raw_pct)
    frag_idx = _parse_positive_int(raw_frag_idx)
    frag_cnt = _parse_positive_int(raw_frag_cnt)
    if pct is None and frag_idx is not None and frag_cnt is not None:
        pct = max(0.0, min(100.0, (frag_idx / frag_cnt) * 100.0))

    parts: list[str] = []
    if pct is not None:
        parts.append(f"{pct:.1f} %")
    if frag_idx is not None and frag_cnt is not None:
        parts.append(f"Frag. {frag_idx}/{frag_cnt}")

    clean_speed = _strip_ansi(raw_speed)
    if clean_speed.lower() not in _UNKNOWN_MARKERS:
        parts.append(clean_speed)

    clean_eta = _strip_ansi(raw_eta)
    if clean_eta.lower() not in _UNKNOWN_MARKERS:
        parts.append(f"ETA {clean_eta}")

    return pct, " · ".join(parts)


def _download_with_yt_dlp(
    stream_url: str,
    raw_stem: Path,
    *,
    referer: str | None,
    ffmpeg_path: Path | None,
    concurrent_fragments: int,
    status: DownloaderStatus,
    lang: str = "en",
    verbose: bool = False,
    progress_callback: DownloadProgressCallback | None = None,
) -> Path:
    """Download using yt-dlp Python API (preferred) or CLI binary with live progress."""
    escaped_stem = str(raw_stem).replace("%", "%%")
    outtmpl = f"{escaped_stem}.%(ext)s"

    headers: dict[str, str] = {"User-Agent": DEFAULT_USER_AGENT}
    if referer:
        headers["Referer"] = referer

    throttle = _ProgressThrottle(progress_callback)

    if status.yt_dlp_python:
        import yt_dlp

        def _hook(data: dict[str, Any]) -> None:
            if not isinstance(data, dict):
                return
            pct, detail = extract_yt_dlp_progress(data, lang=lang)
            is_done = str(data.get("status") or "").lower() == "finished"
            throttle.emit(pct, detail, force=is_done)

        ydl_opts: dict[str, Any] = {
            "outtmpl": outtmpl,
            "noplaylist": True,
            "concurrent_fragment_downloads": concurrent_fragments,
            "http_headers": headers,
            "progress_hooks": [_hook],
        }
        if not verbose:
            ydl_opts["quiet"] = True
            ydl_opts["no_warnings"] = True
            ydl_opts["noprogress"] = True
            ydl_opts["logger"] = _SilentYtdlpLogger()
        if ffmpeg_path is not None:
            ydl_opts["ffmpeg_location"] = str(ffmpeg_path)

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(stream_url, download=True)
            filepath = ""
            if isinstance(info, dict):
                requested = info.get("requested_downloads")
                if isinstance(requested, list) and requested and isinstance(requested[0], dict):
                    filepath = str(requested[0].get("filepath") or "")
                if not filepath:
                    filepath = ydl.prepare_filename(info)
        if not filepath:
            raise AppError(
                "errors.downloader.no_output_path",
                "yt-dlp did not return an output path.",
                http_status=500,
                error_type="download_error",
            )
        return Path(filepath)

    if status.yt_dlp_cli is None:
        raise AppError(
            "errors.downloader.yt_dlp_missing",
            "yt-dlp was not found. Install it with 'pip install yt-dlp' or 'winget install yt-dlp.yt-dlp'.",
            http_status=500,
            error_type="download_error",
        )

    cmd: list[str] = [
        str(status.yt_dlp_cli),
        "--no-playlist",
        "--newline",
        "--no-simulate",
        "--concurrent-fragments",
        str(concurrent_fragments),
        "--user-agent",
        DEFAULT_USER_AGENT,
        "-o",
        outtmpl,
        "--progress-template",
        _CLI_PROGRESS_TEMPLATE,
        "--print",
        f"after_move:{_CLI_FILEPATH_PREFIX}%(filepath)s",
    ]
    if referer:
        cmd.extend(["--referer", referer])
    if ffmpeg_path is not None:
        cmd.extend(["--ffmpeg-location", str(ffmpeg_path)])
    cmd.append(stream_url)

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        raise AppError(
            "errors.downloader.yt_dlp_start",
            f"Failed to start yt-dlp: {exc}",
            {"detail": str(exc)},
            http_status=500,
            error_type="download_error",
        ) from exc

    collected: list[str] = []
    captured_filepath = ""
    fallback_lines: list[str] = []

    assert proc.stdout is not None
    try:
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith(_CLI_PROGRESS_PREFIX):
                pct, detail = _parse_cli_progress_line(stripped)
                throttle.emit(pct, detail)
                continue
            if stripped.startswith(_CLI_FILEPATH_PREFIX):
                captured_filepath = stripped[len(_CLI_FILEPATH_PREFIX) :].strip()
                continue
            collected.append(stripped)
            fallback_lines.append(stripped)
        returncode = proc.wait()
    except Exception:
        proc.kill()
        proc.wait()
        raise
    finally:
        proc.stdout.close()

    if returncode != 0:
        err_detail = collected[-1] if collected else "Unknown error"
        raise AppError(
            "errors.downloader.yt_dlp_failed",
            f"yt-dlp failed (exit code {returncode}): {err_detail}",
            {"code": returncode, "detail": err_detail},
            http_status=500,
            error_type="download_error",
        )

    done_msg = t("pipeline.msg.download_complete", lang=lang)
    if captured_filepath:
        throttle.emit(100.0, done_msg, force=True)
        return Path(captured_filepath)
    if fallback_lines:
        throttle.emit(100.0, done_msg, force=True)
        return Path(fallback_lines[-1])
    raise AppError(
        "errors.downloader.no_output_path",
        "yt-dlp did not return an output path.",
        http_status=500,
        error_type="download_error",
    )


def _download_with_ffmpeg(
    stream_url: str,
    output_path: Path,
    *,
    ffmpeg_path: Path,
    referer: str | None,
    audio_language: str | None,
    audio_title: str | None,
    subtitle_language: str | None,
    lang: str = "en",
    progress_callback: DownloadProgressCallback | None = None,
) -> Path:
    """Download an HLS/DASH/file stream directly into a tagged MKV via FFmpeg."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.parent / f".{output_path.stem}.dl.{os.getpid()}.mkv"

    is_remote = stream_url.lower().startswith(("http://", "https://"))
    cmd: list[str] = [
        str(ffmpeg_path),
        "-hide_banner",
        "-loglevel",
        "info",
        "-y",
        "-progress",
        "pipe:1",
        "-nostats",
    ]
    if is_remote:
        cmd.extend(["-user_agent", DEFAULT_USER_AGENT])
        if referer:
            cmd.extend(["-headers", f"Referer: {referer}\r\n"])

    cmd.extend(["-i", stream_url, "-c", "copy"])
    if audio_language:
        cmd.extend(["-metadata:s:a:0", f"language={audio_language}"])
    if audio_title:
        cmd.extend(["-metadata:s:a:0", f"title={audio_title}"])
    if subtitle_language:
        cmd.extend(["-metadata:s:s:0", f"language={subtitle_language}"])

    cmd.extend(["-f", "matroska", str(tmp_path)])

    throttle = _ProgressThrottle(progress_callback)
    total_duration: float | None = None
    last_speed = ""
    collected: list[str] = []

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        raise AppError(
            "errors.downloader.ffmpeg_start",
            f"Failed to start FFmpeg: {exc}",
            {"detail": str(exc)},
            http_status=500,
            error_type="download_error",
        ) from exc

    assert proc.stdout is not None
    try:
        for raw_line in proc.stdout:
            stripped = raw_line.strip()
            if not stripped:
                continue

            dur_match = _DURATION_RE.search(stripped)
            if dur_match and total_duration is None:
                hours, minutes, seconds = (
                    int(dur_match.group(1)),
                    int(dur_match.group(2)),
                    float(dur_match.group(3)),
                )
                total_duration = hours * 3600 + minutes * 60 + seconds
                continue

            speed_match = _FFMPEG_SPEED_RE.match(stripped)
            if speed_match:
                candidate_speed = speed_match.group(1)
                if candidate_speed.lower() not in _UNKNOWN_MARKERS:
                    last_speed = candidate_speed
                continue

            out_match = _OUT_TIME_US_RE.match(stripped)
            if out_match:
                out_seconds = int(out_match.group(1)) / 1_000_000.0
                if total_duration and total_duration > 0:
                    pct = max(0.0, min(100.0, (out_seconds / total_duration) * 100.0))
                    parts = [f"{pct:.1f} %"]
                    if last_speed:
                        parts.append(last_speed)
                    throttle.emit(pct, " · ".join(parts))
                elif progress_callback is not None and out_seconds > 0:
                    parts = [
                        t(
                            "pipeline.msg.elapsed_loaded",
                            lang=lang,
                            elapsed=_format_elapsed(out_seconds),
                        )
                    ]
                    if last_speed:
                        parts.append(last_speed)
                    throttle.emit(0.0, " · ".join(parts))
                continue

            if stripped == "progress=end":
                throttle.emit(100.0, t("pipeline.msg.download_complete", lang=lang), force=True)
                continue

            collected.append(stripped)
        returncode = proc.wait()
    except Exception:
        proc.kill()
        proc.wait()
        tmp_path.unlink(missing_ok=True)
        raise
    finally:
        proc.stdout.close()

    if returncode != 0:
        tmp_path.unlink(missing_ok=True)
        err_detail = collected[-1] if collected else "Unknown error"
        raise AppError(
            "errors.downloader.ffmpeg_failed",
            f"FFmpeg download failed (exit code {returncode}): {err_detail}",
            {"code": returncode, "detail": err_detail},
            http_status=500,
            error_type="download_error",
        )

    os.replace(tmp_path, output_path)
    return output_path


def download_stream(
    stream_url: str,
    output_path: Path | str,
    *,
    referer: str | None = None,
    audio_language: str | None = None,
    audio_title: str | None = None,
    subtitle_language: str | None = None,
    config: AppConfig | None = None,
    lang: str = "en",
    progress_callback: DownloadProgressCallback | None = None,
) -> Path:
    """Download ``stream_url`` into a language-tagged ``.mkv`` file."""
    if not isinstance(stream_url, str) or not stream_url.strip():
        raise AppValueError(
            "errors.downloader.invalid_url",
            "No valid stream URL was provided.",
        )

    cfg = config or AppConfig()
    cleaned_url = stream_url.strip()
    target_path = Path(output_path)
    if target_path.suffix.lower() != ".mkv":
        target_path = target_path.with_suffix(".mkv")
    target_path.parent.mkdir(parents=True, exist_ok=True)

    status = detect_downloader_status()
    backend_pref = cfg.downloader_backend
    has_yt_dlp = status.yt_dlp_python or status.yt_dlp_cli is not None

    use_yt_dlp = False
    if backend_pref == "yt-dlp":
        if not has_yt_dlp:
            raise AppError(
                "errors.downloader.yt_dlp_missing",
                "yt-dlp was not found. Install it with 'pip install yt-dlp' or 'winget install yt-dlp.yt-dlp'.",
                http_status=500,
                error_type="download_error",
            )
        use_yt_dlp = True
    elif backend_pref == "ffmpeg":
        if status.ffmpeg_path is None:
            raise AppError(
                "errors.downloader.ffmpeg_missing",
                "FFmpeg was not found. Install it with 'winget install Gyan.FFmpeg'.",
                http_status=500,
                error_type="download_error",
            )
        use_yt_dlp = False
    else:
        if has_yt_dlp:
            use_yt_dlp = True
        elif status.ffmpeg_path is not None:
            use_yt_dlp = False
        else:
            raise AppError(
                "errors.downloader.none_available",
                "Neither yt-dlp nor FFmpeg was found. Install yt-dlp ('pip install yt-dlp') or FFmpeg ('winget install Gyan.FFmpeg').",
                http_status=500,
                error_type="download_error",
            )

    if use_yt_dlp:
        raw_stem = target_path.parent / f".{target_path.stem}.raw.{os.getpid()}"

        def _scaled_yt_progress(pct: float, detail: str) -> None:
            if progress_callback is not None:
                if status.ffmpeg_path is not None:
                    progress_callback(max(0.0, min(95.0, pct * 0.95)), detail)
                else:
                    progress_callback(max(0.0, min(100.0, pct)), detail)

        raw_path = _download_with_yt_dlp(
            cleaned_url,
            raw_stem,
            referer=referer,
            ffmpeg_path=status.ffmpeg_path,
            concurrent_fragments=cfg.concurrent_fragments,
            status=status,
            lang=lang,
            verbose=cfg.verbose,
            progress_callback=_scaled_yt_progress if progress_callback is not None else None,
        )
        try:
            if status.ffmpeg_path is not None:
                if progress_callback is not None:
                    progress_callback(96.0, t("pipeline.msg.remux_tagging", lang=lang))
                tagged = remux_and_tag_mkv(
                    raw_path,
                    target_path,
                    ffmpeg_path=status.ffmpeg_path,
                    audio_language=audio_language,
                    audio_title=audio_title,
                    subtitle_language=subtitle_language,
                )
                if progress_callback is not None:
                    progress_callback(100.0, t("pipeline.msg.done_short", lang=lang))
                return tagged
            os.replace(raw_path, target_path)
            if progress_callback is not None:
                progress_callback(100.0, t("pipeline.msg.done_short", lang=lang))
            return target_path
        finally:
            if raw_path.exists() and raw_path.resolve() != target_path.resolve():
                raw_path.unlink(missing_ok=True)

    assert status.ffmpeg_path is not None
    result = _download_with_ffmpeg(
        cleaned_url,
        target_path,
        ffmpeg_path=status.ffmpeg_path,
        referer=referer,
        audio_language=audio_language,
        audio_title=audio_title,
        subtitle_language=subtitle_language,
        lang=lang,
        progress_callback=progress_callback,
    )
    if progress_callback is not None:
        progress_callback(100.0, t("pipeline.msg.done_short", lang=lang))
    return result
