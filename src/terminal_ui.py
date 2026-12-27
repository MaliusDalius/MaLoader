"""Thread-safe single-line in-place terminal status display (stdlib only)."""

from __future__ import annotations

import os
import re
import shutil
import sys
import threading
import time
from typing import Any, TextIO
from urllib.parse import urlparse

_WHITESPACE_RE = re.compile(r"\s+")
_ANSI_RESET = "\x1b[0m"
_ANSI_GREEN = "\x1b[32m"
_ANSI_RED = "\x1b[31m"
_ANSI_CLEAR_EOL = "\x1b[K"
_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


def enable_ansi_support(stream: TextIO | None = None) -> bool:
    """Best-effort enablement of VT100 ANSI escapes on Windows consoles."""
    if sys.platform != "win32":
        return True
    target = stream if stream is not None else sys.stdout
    try:
        if not hasattr(target, "isatty") or not target.isatty():
            return False
        import ctypes

        kernel32 = ctypes.windll.kernel32
        fileno = target.fileno()
        std_handle = -11 if fileno == 1 else (-12 if fileno == 2 else None)
        if std_handle is None:
            return False
        handle = kernel32.GetStdHandle(std_handle)
        if handle in (0, -1):
            return False
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        new_mode = mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING
        if not kernel32.SetConsoleMode(handle, new_mode):
            return False
        return True
    except Exception:
        return False


def _clean_single_line(text: str | None) -> str:
    if not text:
        return ""
    return _WHITESPACE_RE.sub(" ", str(text)).strip()


def _truncate(text: str, max_len: int) -> str:
    if max_len <= 0:
        return ""
    if len(text) <= max_len:
        return text
    if max_len <= 3:
        return text[:max_len]
    return text[: max_len - 3] + "..."


def _supports_unicode_blocks(stream: TextIO) -> bool:
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        "█░".encode(encoding)
        return True
    except (LookupError, UnicodeEncodeError):
        return False


def format_episode_label(url: str, item: dict[str, Any] | None = None) -> str:
    """Build a compact single-line episode label for the terminal bar."""
    if isinstance(item, dict):
        series = _clean_single_line(item.get("anime") or item.get("slug") or "")
        season_key = str(item.get("seasonKey") or item.get("season") or "").strip().lower()
        ep_raw = item.get("episode")
        ep_num: int | None = None
        if ep_raw is not None and not isinstance(ep_raw, bool):
            try:
                ep_num = int(ep_raw)
            except (TypeError, ValueError):
                ep_num = None

        if season_key in {"0", "filme", "movies"}:
            tag = f"Movie_{ep_num:02d}" if ep_num is not None else "Movie"
        elif season_key.isdigit():
            s_num = int(season_key)
            tag = f"S{s_num:02d}E{ep_num:02d}" if ep_num is not None else f"S{s_num:02d}"
        elif ep_num is not None:
            tag = f"E{ep_num:02d}"
        else:
            tag = ""

        combined = " ".join(part for part in (series, tag) if part)
        if combined:
            return combined

    parsed = urlparse((url or "").strip())
    tail = [seg for seg in parsed.path.split("/") if seg]
    if len(tail) >= 2:
        return _clean_single_line(" ".join(tail[-2:]))
    if tail:
        return _clean_single_line(tail[-1])
    return _clean_single_line(url) or "episode"


class TerminalStatusDisplay:
    """Renders a single in-place updating progress bar for the current episode."""

    def __init__(
        self,
        stream: TextIO | None = None,
        *,
        use_ansi: bool | None = None,
        use_color: bool | None = None,
        enabled: bool = True,
        bar_width: int = 22,
        width: int | None = None,
        min_refresh_interval: float = 0.05,
    ) -> None:
        self._stream: TextIO = stream if stream is not None else sys.stdout
        self._lock = threading.RLock()
        self.enabled = enabled
        self._bar_width = max(8, int(bar_width))
        self._fixed_width = width
        self._min_refresh_interval = max(0.0, float(min_refresh_interval))

        is_tty = bool(hasattr(self._stream, "isatty") and self._stream.isatty())
        if use_ansi is None:
            self._use_ansi = is_tty
        else:
            self._use_ansi = bool(use_ansi)

        self._ansi_escapes = False
        if self._use_ansi:
            if is_tty:
                self._ansi_escapes = enable_ansi_support(self._stream)
            else:
                self._ansi_escapes = True

        if use_color is None:
            no_color = bool(os.environ.get("NO_COLOR"))
            self._use_color = self._use_ansi and self._ansi_escapes and is_tty and not no_color
        else:
            self._use_color = bool(use_color)

        if _supports_unicode_blocks(self._stream):
            self._fill_char = "█"
            self._empty_char = "░"
        else:
            self._fill_char = "#"
            self._empty_char = "-"

        self._active = False
        self._label = ""
        self._index: int | None = None
        self._total: int | None = None
        self._stage = ""
        self._progress = 0.0
        self._message = ""
        self._last_line_len = 0
        self._last_rendered_line = ""
        self._last_render_ts = 0.0
        self._last_milestone_stage = ""
        self._last_milestone_bucket = -1

    def _term_width(self) -> int:
        if self._fixed_width is not None and self._fixed_width > 20:
            return int(self._fixed_width)
        return max(40, shutil.get_terminal_size((100, 24)).columns)

    def _build_bar(self, pct: float, width: int) -> str:
        clamped = max(0.0, min(100.0, pct))
        filled = int(round((clamped / 100.0) * width))
        return self._fill_char * filled + self._empty_char * (width - filled)

    def _format_status_line(self) -> str:
        max_cols = max(20, self._term_width() - 1)

        prefix_parts: list[str] = []
        if self._index is not None and self._total is not None and self._total > 0:
            prefix_parts.append(f"[{self._index}/{self._total}]")
        elif self._index is not None:
            prefix_parts.append(f"[{self._index}]")

        label = _clean_single_line(self._label) or "episode"
        stage = _clean_single_line(self._stage)
        detail = _clean_single_line(self._message)
        pct = max(0.0, min(100.0, self._progress))
        pct_text = f"{pct:5.1f}%"

        bar_width = self._bar_width
        if max_cols < 65:
            bar_width = min(bar_width, 12)
        bar = f"[{self._build_bar(pct, bar_width)}]"

        head_parts = list(prefix_parts)
        head_parts.append(label)
        if stage:
            head_parts.append(f"[{stage}]")
        head = " ".join(head_parts)

        core_right = f"{bar} {pct_text}"
        if detail:
            full = f"{head} {core_right} | {detail}"
        else:
            full = f"{head} {core_right}"

        if len(full) <= max_cols:
            return full

        # Shrink detail first, then label, keeping the bar + pct intact when possible.
        if detail:
            overhead = len(head) + 1 + len(core_right) + 3
            remaining = max_cols - overhead
            if remaining >= 10:
                return f"{head} {core_right} | {_truncate(detail, remaining)}"
            without_detail = f"{head} {core_right}"
            if len(without_detail) <= max_cols:
                return without_detail

        prefix_str = (" ".join(prefix_parts) + " ") if prefix_parts else ""
        stage_str = f" [{stage}]" if stage else ""
        avail_label = max_cols - len(prefix_str) - len(stage_str) - 1 - len(core_right)
        if avail_label >= 8:
            return f"{prefix_str}{_truncate(label, avail_label)}{stage_str} {core_right}"

        return _truncate(full, max_cols)

    def _write_inplace(self, line: str) -> None:
        pad = max(0, self._last_line_len - len(line))
        suffix = _ANSI_CLEAR_EOL if self._ansi_escapes else (" " * pad)
        if self._ansi_escapes and pad > 0:
            # Clear-to-EOL handles exact width without extra trailing spaces.
            self._stream.write(f"\r{line}{suffix}")
        else:
            self._stream.write(f"\r{line}{' ' * pad}")
        self._stream.flush()
        self._last_line_len = len(line)
        self._last_rendered_line = line

    def _clear_inplace_unlocked(self) -> None:
        if self._last_line_len <= 0:
            return
        if self._use_ansi:
            if self._ansi_escapes:
                self._stream.write(f"\r{_ANSI_CLEAR_EOL}")
            else:
                self._stream.write(f"\r{' ' * self._last_line_len}\r")
            self._stream.flush()
        self._last_line_len = 0
        self._last_rendered_line = ""

    def _render_unlocked(self, *, force: bool = False) -> None:
        if not self.enabled or not self._active:
            return
        now = time.monotonic()
        if not self._use_ansi:
            bucket = int(max(0.0, min(100.0, self._progress)) // 25)
            stage = _clean_single_line(self._stage)
            if (
                not force
                and stage == self._last_milestone_stage
                and bucket == self._last_milestone_bucket
            ):
                return
            self._last_milestone_stage = stage
            self._last_milestone_bucket = bucket
            line = self._format_status_line()
            self._stream.write(f"{line}\n")
            self._stream.flush()
            self._last_rendered_line = line
            self._last_render_ts = now
            return

        if not force and (now - self._last_render_ts) < self._min_refresh_interval:
            return
        line = self._format_status_line()
        if not force and line == self._last_rendered_line:
            return
        self._write_inplace(line)
        self._last_render_ts = now

    def begin_episode(
        self,
        label: str,
        *,
        index: int | None = None,
        total: int | None = None,
    ) -> None:
        """Start tracking a new active episode and draw its initial status bar."""
        with self._lock:
            self._active = True
            self._label = _clean_single_line(label) or "episode"
            self._index = index
            self._total = total
            self._stage = ""
            self._progress = 0.0
            self._message = ""
            self._last_milestone_stage = ""
            self._last_milestone_bucket = -1
            self._last_rendered_line = ""
            self._render_unlocked(force=True)

    def update(
        self,
        progress: float | None = None,
        message: str | None = None,
        *,
        stage: str | None = None,
        label: str | None = None,
    ) -> None:
        """Update the active episode status bar in place."""
        with self._lock:
            if not self.enabled:
                return
            if not self._active:
                self._active = True
                if label:
                    self._label = _clean_single_line(label)
            elif label:
                self._label = _clean_single_line(label)

            stage_changed = False
            if stage is not None:
                clean_stage = _clean_single_line(stage)
                if clean_stage != self._stage:
                    self._stage = clean_stage
                    stage_changed = True
            if progress is not None:
                self._progress = max(0.0, min(100.0, float(progress)))
            if message is not None:
                self._message = _clean_single_line(message)

            force = stage_changed or self._progress >= 100.0
            self._render_unlocked(force=force)

    def finish_episode(
        self,
        ok: bool,
        summary: str,
        *,
        label: str | None = None,
    ) -> None:
        """Clear the active bar and print a single permanent result line."""
        with self._lock:
            if not self.enabled:
                self._active = False
                return
            ep_label = _clean_single_line(label) if label else self._label
            clean_summary = _clean_single_line(summary)
            prefix_parts: list[str] = []
            if self._index is not None and self._total is not None and self._total > 0:
                prefix_parts.append(f"[{self._index}/{self._total}]")
            tag = "[OK] " if ok else "[ERR]"
            if self._use_color:
                color = _ANSI_GREEN if ok else _ANSI_RED
                tag = f"{color}{tag}{_ANSI_RESET}"

            parts = [tag]
            if prefix_parts:
                parts.append(prefix_parts[0])
            if ep_label:
                parts.append(ep_label)
            text = " ".join(parts)
            if clean_summary:
                text = f"{text} — {clean_summary}"

            self._clear_inplace_unlocked()
            self._stream.write(f"{text}\n")
            self._stream.flush()
            self._active = False
            self._label = ""
            self._index = None
            self._total = None
            self._stage = ""
            self._progress = 0.0
            self._message = ""
            self._last_milestone_stage = ""
            self._last_milestone_bucket = -1

    def clear_line(self) -> None:
        """Clear any active in-place progress line without printing a newline."""
        with self._lock:
            self._clear_inplace_unlocked()

    def info(self, text: str) -> None:
        """Print a clean line without corrupting the active progress bar."""
        with self._lock:
            if not self.enabled:
                return
            was_active = self._active
            self._clear_inplace_unlocked()
            self._stream.write(f"{text}\n")
            self._stream.flush()
            if was_active and self._use_ansi:
                self._render_unlocked(force=True)
