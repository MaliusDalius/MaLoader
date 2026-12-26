"""Cross-platform discovery of external tools (MKVToolNix and FFmpeg)."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

from .exceptions import ToolNotFoundError
from .models import EnvironmentStatus, MergeConfig, ToolPaths

_ENV_VARS: dict[str, str] = {
    "mkvmerge": "MKVMERGE_PATH",
    "ffmpeg": "FFMPEG_PATH",
    "ffprobe": "FFPROBE_PATH",
}


def _standard_search_dirs(tool_name: str) -> list[Path]:
    """Return standard OS-specific installation directories for a media tool."""
    system = platform.system().lower()
    dirs: list[Path] = []
    if system == "windows":
        if tool_name == "mkvmerge":
            program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
            program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
            local_app_data = os.environ.get("LOCALAPPDATA", "")
            dirs.extend(
                [
                    Path(program_files) / "MKVToolNix",
                    Path(program_files_x86) / "MKVToolNix",
                ]
            )
            if local_app_data:
                dirs.append(Path(local_app_data) / "Programs" / "MKVToolNix")
        else:
            program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
            dirs.extend(
                [
                    Path(program_files) / "ffmpeg" / "bin",
                    Path(r"C:\ffmpeg\bin"),
                ]
            )
    elif system == "darwin":
        if tool_name == "mkvmerge":
            apps_dir = Path("/Applications")
            if apps_dir.is_dir():
                for candidate in sorted(apps_dir.glob("MKVToolNix*.app/Contents/MacOS"), reverse=True):
                    dirs.append(candidate)
        dirs.extend([Path("/opt/homebrew/bin"), Path("/usr/local/bin")])
    else:
        dirs.extend([Path("/usr/bin"), Path("/usr/local/bin"), Path("/snap/bin")])
    return dirs


def find_tool(
    tool_name: str,
    explicit_path: str | Path | None = None,
) -> Path | None:
    """Locate an executable by checking explicit path, env var, PATH, and standard dirs."""
    exe_name = f"{tool_name}.exe" if platform.system().lower() == "windows" else tool_name

    # 1. Explicit path from caller / config
    if explicit_path:
        candidate = Path(explicit_path)
        if candidate.is_dir():
            candidate = candidate / exe_name
        if candidate.is_file():
            return candidate.resolve()

    # 2. Environment variable override
    env_var = _ENV_VARS.get(tool_name)
    if env_var:
        env_value = os.environ.get(env_var)
        if env_value:
            candidate = Path(env_value)
            if candidate.is_dir():
                candidate = candidate / exe_name
            if candidate.is_file():
                return candidate.resolve()

    # 3. System PATH
    found = shutil.which(tool_name)
    if found:
        return Path(found).resolve()

    # 4. Standard OS install locations
    for directory in _standard_search_dirs(tool_name):
        candidate = directory / exe_name
        if candidate.is_file():
            return candidate.resolve()

    return None


def get_tool_version(binary_path: Path | None, tool_name: str) -> str | None:
    """Query the first line of version output for a tool, or None on failure."""
    if binary_path is None:
        return None
    flag = "--version" if tool_name == "mkvmerge" else "-version"
    try:
        proc = subprocess.run(
            [str(binary_path), flag],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (proc.stdout or proc.stderr or "").strip()
    if not output:
        return None
    return output.splitlines()[0].strip()


def parse_mkvmerge_major_version(version_str: str | None) -> int | None:
    """Extract the major version number from an `mkvmerge --version` line."""
    if not version_str:
        return None
    match = re.search(r"v(\d+)\.", version_str)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(\d+)\.\d+", version_str)
    if match:
        return int(match.group(1))
    return None


def get_install_hints(os_name: str | None = None) -> str:
    """Return concise OS-specific installation instructions for MKVToolNix and FFmpeg."""
    system = (os_name or platform.system()).lower()
    if system == "windows":
        return (
            "Install MKVToolNix (recommended) or FFmpeg:\n"
            "  MKVToolNix: winget install MoritzBunkus.MKVToolNix\n"
            "  FFmpeg:     winget install Gyan.FFmpeg\n"
            "Or set MKVMERGE_PATH / FFMPEG_PATH / FFPROBE_PATH environment variables."
        )
    if system == "darwin":
        return (
            "Install MKVToolNix (recommended) or FFmpeg:\n"
            "  MKVToolNix: brew install mkvtoolnix\n"
            "  FFmpeg:     brew install ffmpeg\n"
            "Or set MKVMERGE_PATH / FFMPEG_PATH / FFPROBE_PATH environment variables."
        )
    return (
        "Install MKVToolNix (recommended) or FFmpeg:\n"
        "  Debian/Ubuntu: sudo apt install mkvtoolnix  (or ffmpeg)\n"
        "  Arch Linux:    sudo pacman -S mkvtoolnix-cli (or ffmpeg)\n"
        "  Fedora:        sudo dnf install mkvtoolnix  (or ffmpeg)\n"
        "Or set MKVMERGE_PATH / FFMPEG_PATH / FFPROBE_PATH environment variables."
    )


def discover_tools(
    *,
    mkvmerge_path: str | Path | None = None,
    ffmpeg_path: str | Path | None = None,
    ffprobe_path: str | Path | None = None,
    query_versions: bool = True,
) -> ToolPaths:
    """Discover all supported external tools and optionally query their versions."""
    mkvmerge = find_tool("mkvmerge", mkvmerge_path)
    ffmpeg = find_tool("ffmpeg", ffmpeg_path)
    ffprobe = find_tool("ffprobe", ffprobe_path)

    return ToolPaths(
        mkvmerge=mkvmerge,
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
        mkvmerge_version=get_tool_version(mkvmerge, "mkvmerge") if query_versions else None,
        ffmpeg_version=get_tool_version(ffmpeg, "ffmpeg") if query_versions else None,
        ffprobe_version=get_tool_version(ffprobe, "ffprobe") if query_versions else None,
    )


def resolve_backend(config: MergeConfig) -> tuple[str, ToolPaths]:
    """Resolve the active backend ('mkvmerge' or 'ffmpeg') and its tool paths."""
    paths = discover_tools(
        mkvmerge_path=config.mkvmerge_path,
        ffmpeg_path=config.ffmpeg_path,
        ffprobe_path=config.ffprobe_path,
        query_versions=True,
    )
    hints = get_install_hints()

    if config.backend == "mkvmerge":
        if paths.mkvmerge is None:
            raise ToolNotFoundError(
                "Requested backend 'mkvmerge' was not found on this system.",
                missing_tools=("mkvmerge",),
                install_hints=hints,
            )
        return "mkvmerge", paths

    if config.backend == "ffmpeg":
        missing = [
            name
            for name, p in (("ffmpeg", paths.ffmpeg), ("ffprobe", paths.ffprobe))
            if p is None
        ]
        if missing:
            raise ToolNotFoundError(
                f"Requested backend 'ffmpeg' requires missing tool(s): {', '.join(missing)}.",
                missing_tools=missing,
                install_hints=hints,
            )
        return "ffmpeg", paths

    # Auto mode: prefer mkvmerge, fall back to ffmpeg + ffprobe
    if paths.mkvmerge is not None:
        return "mkvmerge", paths
    if paths.ffmpeg is not None and paths.ffprobe is not None:
        return "ffmpeg", paths

    missing_tools: list[str] = ["mkvmerge"]
    if paths.ffmpeg is None:
        missing_tools.append("ffmpeg")
    if paths.ffprobe is None:
        missing_tools.append("ffprobe")
    raise ToolNotFoundError(
        "No supported muxing backend found (need MKVToolNix 'mkvmerge', or both 'ffmpeg' and 'ffprobe').",
        missing_tools=missing_tools,
        install_hints=hints,
    )


def check_environment(
    *,
    mkvmerge_path: str | Path | None = None,
    ffmpeg_path: str | Path | None = None,
    ffprobe_path: str | Path | None = None,
) -> EnvironmentStatus:
    """Return a structured status report of installed media tools."""
    paths = discover_tools(
        mkvmerge_path=mkvmerge_path,
        ffmpeg_path=ffmpeg_path,
        ffprobe_path=ffprobe_path,
        query_versions=True,
    )
    recommended: str | None = None
    if paths.mkvmerge is not None:
        recommended = "mkvmerge"
    elif paths.ffmpeg is not None and paths.ffprobe is not None:
        recommended = "ffmpeg"

    return EnvironmentStatus(
        os_name=platform.system(),
        paths=paths,
        recommended_backend=recommended,
        mkvmerge_available=paths.mkvmerge is not None,
        ffmpeg_available=paths.ffmpeg is not None,
        ffprobe_available=paths.ffprobe is not None,
        install_hints=get_install_hints(),
    )
