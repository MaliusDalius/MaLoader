"""Exception hierarchy for mkv_merger."""

from __future__ import annotations

from collections.abc import Sequence


class MkvMergerError(Exception):
    """Base exception for all mkv_merger errors."""


class ToolNotFoundError(MkvMergerError):
    """Raised when required external tools (mkvmerge / ffmpeg / ffprobe) are missing."""

    def __init__(
        self,
        message: str,
        *,
        missing_tools: Sequence[str] = (),
        install_hints: str | None = None,
    ) -> None:
        self.missing_tools: tuple[str, ...] = tuple(missing_tools)
        self.install_hints: str | None = install_hints
        full_message = message if not install_hints else f"{message}\n\n{install_hints}"
        super().__init__(full_message)


class ProbeError(MkvMergerError):
    """Raised when inspecting an input media file fails."""

    def __init__(
        self,
        message: str,
        *,
        path: str | None = None,
        returncode: int | None = None,
        stderr: str | None = None,
    ) -> None:
        self.path = path
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(message)


class ValidationError(MkvMergerError):
    """Raised when inputs or configuration fail validation."""


class NoMatchingTracksError(MkvMergerError):
    """Raised when no audio track matches the requested language(s) and fallback is disabled."""


class MergeError(MkvMergerError):
    """Raised when the muxing subprocess fails."""

    def __init__(
        self,
        message: str,
        *,
        returncode: int | None = None,
        stderr: str | None = None,
        command: Sequence[str] = (),
    ) -> None:
        self.returncode = returncode
        self.stderr = stderr
        self.command: tuple[str, ...] = tuple(command)
        super().__init__(message)
