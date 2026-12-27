#!/usr/bin/env python3
"""Build a standalone PyInstaller executable and release archive for MaLoader."""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _default_version() -> str:
    try:
        from src import __version__

        return str(__version__)
    except Exception:
        return "0.2.0"


def _platform_tag() -> tuple[str, str]:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        os_tag = "macos"
    elif sys_name.startswith("win"):
        os_tag = "windows"
    else:
        os_tag = "linux"

    raw_arch = platform.machine().lower()
    arch_map = {
        "x86_64": "x64",
        "amd64": "x64",
        "arm64": "arm64",
        "aarch64": "arm64",
    }
    arch_tag = arch_map.get(raw_arch, raw_arch or "unknown")
    return os_tag, arch_tag


def build_pyinstaller_command(
    *,
    work_dir: Path,
    dist_dir: Path,
    name: str = "maloader",
) -> list[str]:
    """Construct the cross-platform PyInstaller --onefile command."""
    sep = os.pathsep
    locales_src = PROJECT_ROOT / "locales"
    static_src = PROJECT_ROOT / "tools" / "ui" / "static"
    entry_script = PROJECT_ROOT / "src" / "main.py"

    hidden_imports = (
        "i18n",
        "src",
        "src.cli",
        "src.config",
        "src.downloader",
        "src.extractor_bridge",
        "src.merger_bridge",
        "src.pipeline",
        "src.quality_probe",
        "src.resolver",
        "src.terminal_ui",
        "src.tui",
        "tools.ui",
        "tools.ui.aniworld_client",
        "tools.ui.app",
        "tools.ui.queue_manager",
        "tools.ui.settings_manager",
        "tools.extractor",
        "tools.extractor.stream_detector",
        "tools.merger.mkv_merger",
    )

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name",
        name,
        "--paths",
        str(PROJECT_ROOT),
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(work_dir),
        "--add-data",
        f"{locales_src}{sep}locales",
        "--add-data",
        f"{static_src}{sep}tools/ui/static",
        "--collect-submodules",
        "yt_dlp",
    ]
    for mod in hidden_imports:
        cmd.extend(["--hidden-import", mod])
    cmd.append(str(entry_script))
    return cmd


def _write_sha256(archive_path: Path) -> Path:
    digest = hashlib.sha256()
    with archive_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    checksum_path = archive_path.with_suffix(archive_path.suffix + ".sha256")
    checksum_path.write_text(f"{digest.hexdigest()}  {archive_path.name}\n", encoding="utf-8")
    return checksum_path


def _package_archive(binary_path: Path, output_dir: Path, stem: str, os_tag: str) -> Path:
    extras = [PROJECT_ROOT / "README.md", PROJECT_ROOT / "LICENSE"]
    output_dir.mkdir(parents=True, exist_ok=True)
    if os_tag == "windows":
        archive_path = output_dir / f"{stem}.zip"
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(binary_path, arcname=f"{stem}/{binary_path.name}")
            for extra in extras:
                if extra.is_file():
                    zf.write(extra, arcname=f"{stem}/{extra.name}")
        return archive_path

    archive_path = output_dir / f"{stem}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tf:
        tf.add(binary_path, arcname=f"{stem}/{binary_path.name}")
        for extra in extras:
            if extra.is_file():
                tf.add(extra, arcname=f"{stem}/{extra.name}")
    return archive_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone MaLoader release binary.")
    parser.add_argument("--version", default=_default_version(), help="Release version string (without 'v' prefix).")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "dist" / "release",
        help="Destination folder for the packaged archive and checksum.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print the build plan without running PyInstaller.")
    args = parser.parse_args(argv)

    os_tag, arch_tag = _platform_tag()
    version = str(args.version).strip().lstrip("v") or _default_version()
    exe_name = "maloader.exe" if os_tag == "windows" else "maloader"
    stem = f"maloader-{version}-{os_tag}-{arch_tag}"
    ext = "zip" if os_tag == "windows" else "tar.gz"
    archive_path = Path(args.output_dir) / f"{stem}.{ext}"

    work_dir = PROJECT_ROOT / "build" / "pyinstaller"
    dist_dir = PROJECT_ROOT / "dist" / "bin"
    cmd = build_pyinstaller_command(work_dir=work_dir, dist_dir=dist_dir, name="maloader")

    if args.dry_run:
        print(f"Release target: {stem}")
        print(f"Archive path:   {archive_path}")
        print(f"Binary name:    {exe_name}")
        print("PyInstaller command:")
        print("  " + " ".join(cmd))
        return 0

    if work_dir.exists():
        shutil.rmtree(work_dir)
    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

    print(f"Building standalone binary for {stem}...")
    subprocess.run(cmd, check=True, cwd=str(PROJECT_ROOT))

    binary_path = dist_dir / exe_name
    if not binary_path.is_file():
        raise FileNotFoundError(f"Expected built binary not found: {binary_path}")

    print("Smoke-testing built binary...")
    subprocess.run([str(binary_path), "--version"], check=True)
    subprocess.run([str(binary_path), "--help"], check=True, stdout=subprocess.DEVNULL)

    built_archive = _package_archive(binary_path, Path(args.output_dir), stem, os_tag)
    checksum_file = _write_sha256(built_archive)
    print(f"Created archive:  {built_archive}")
    print(f"Created checksum: {checksum_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
