"""MaLoader orchestration configuration, language profiles, and path helpers."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def get_runtime_base_dir() -> Path:
    """Return the base directory for user-writable runtime folders (e.g. downloads/).

    Uses ``Path.cwd()`` when running from a frozen PyInstaller binary or an
    installed wheel in site-packages, and ``PROJECT_ROOT`` for source checkouts.
    """
    if getattr(sys, "frozen", False):
        return Path.cwd()
    root_parts = {part.lower() for part in PROJECT_ROOT.parts}
    if "site-packages" in root_parts or "dist-packages" in root_parts:
        return Path.cwd()
    return PROJECT_ROOT

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


@dataclass(frozen=True)
class LanguageProfile:
    """Mapping between AniWorld language codes and canonical MKV metadata."""

    code: str
    label: str
    audio_iso: str
    subtitle_iso: str | None
    audio_title: str
    is_hardsub: bool = False


LANGUAGE_PROFILES: dict[str, LanguageProfile] = {
    "ger-dub": LanguageProfile(
        code="ger-dub",
        label="GerDub",
        audio_iso="deu",
        subtitle_iso=None,
        audio_title="German (GerDub)",
        is_hardsub=False,
    ),
    "eng-dub": LanguageProfile(
        code="eng-dub",
        label="EngDub",
        audio_iso="eng",
        subtitle_iso=None,
        audio_title="English (EngDub)",
        is_hardsub=False,
    ),
    "jap-dub": LanguageProfile(
        code="jap-dub",
        label="JapDub",
        audio_iso="jpn",
        subtitle_iso=None,
        audio_title="Japanese (JapDub)",
        is_hardsub=False,
    ),
    "ger-sub": LanguageProfile(
        code="ger-sub",
        label="GerSub",
        audio_iso="jpn",
        subtitle_iso="deu",
        audio_title="Japanese (GerSub)",
        is_hardsub=True,
    ),
    "eng-sub": LanguageProfile(
        code="eng-sub",
        label="EngSub",
        audio_iso="jpn",
        subtitle_iso="eng",
        audio_title="Japanese (EngSub)",
        is_hardsub=True,
    ),
    "eng-ger-sub": LanguageProfile(
        code="eng-ger-sub",
        label="Eng/GerSub",
        audio_iso="eng",
        subtitle_iso="deu",
        audio_title="English (Eng/GerSub)",
        is_hardsub=True,
    ),
}


def get_language_profile(code: str | None) -> LanguageProfile:
    """Return the LanguageProfile for an AniWorld code, or a clean fallback."""
    cleaned = (code or "").strip().lower()
    if cleaned in LANGUAGE_PROFILES:
        return LANGUAGE_PROFILES[cleaned]
    fallback_code = cleaned or "default"
    fallback_label = (code or "").strip() or "Default"
    return LanguageProfile(
        code=fallback_code,
        label=fallback_label,
        audio_iso="und",
        subtitle_iso=None,
        audio_title=fallback_label,
        is_hardsub=False,
    )


DownloaderBackend = Literal["auto", "yt-dlp", "ffmpeg"]
MergerBackend = Literal["auto", "mkvmerge", "ffmpeg"]


@dataclass
class AppConfig:
    """Runtime configuration connecting UI, resolver, extractor, downloader, and merger."""

    download_dir: Path = field(default_factory=lambda: get_runtime_base_dir() / "downloads")
    temp_dir: Path = field(default_factory=lambda: get_runtime_base_dir() / "downloads" / ".tmp")
    host: str = "127.0.0.1"
    port: int = 5050
    base_url: str = "https://aniworld.to"
    open_browser: bool = True
    preferred_languages: tuple[str, ...] = (
        "ger-dub",
        "eng-dub",
        "ger-sub",
        "eng-sub",
        "jap-dub",
    )
    download_all_languages: bool = False
    merge_languages: bool = True
    deduplicate_audio_languages: bool = True
    preferred_hosters: tuple[str, ...] = (
        "voe",
        "vidmoly",
        "filemoon",
        "vidoza",
        "doodstream",
        "streamtape",
        "luluvdo",
        "speedfiles",
    )
    extractor_timeout: float = 20.0
    extractor_headless: bool = True
    browser_path: str | None = None
    concurrent_fragments: int = 4
    downloader_backend: DownloaderBackend = "auto"
    merger_backend: MergerBackend = "auto"
    overwrite: bool = True
    keep_temp_files: bool = False
    organize_folders: bool = True
    verbose: bool = False
    request_timeout: tuple[int, int] = (8, 15)

    def to_ui_settings(self) -> dict[str, Any]:
        """Serialize the UI-configurable subset matching tools.ui.DEFAULT_SETTINGS."""
        return {
            "download_dir": str(self.download_dir),
            "organize_folders": bool(self.organize_folders),
            "preferred_languages": list(self.preferred_languages),
            "download_all_languages": bool(self.download_all_languages),
            "merge_languages": bool(self.merge_languages),
            "deduplicate_audio_languages": bool(self.deduplicate_audio_languages),
            "preferred_hosters": list(self.preferred_hosters),
            "downloader_backend": self.downloader_backend,
            "concurrent_fragments": int(self.concurrent_fragments),
            "merger_backend": self.merger_backend,
            "extractor_timeout": float(self.extractor_timeout),
            "extractor_headless": bool(self.extractor_headless),
            "overwrite": bool(self.overwrite),
            "keep_temp_files": bool(self.keep_temp_files),
        }

    def with_ui_settings(self, settings: dict[str, Any] | None) -> AppConfig:
        """Return a copy of this AppConfig updated with values from the UI."""
        if not settings:
            return self

        updates: dict[str, Any] = {}

        if "download_dir" in settings and settings["download_dir"] is not None:
            resolved_dir = _resolve_download_dir(settings["download_dir"])
            updates["download_dir"] = resolved_dir
            updates["temp_dir"] = resolved_dir / ".tmp"

        for bool_field in (
            "organize_folders",
            "download_all_languages",
            "merge_languages",
            "deduplicate_audio_languages",
            "extractor_headless",
            "overwrite",
            "keep_temp_files",
        ):
            if bool_field in settings and settings[bool_field] is not None:
                updates[bool_field] = bool(settings[bool_field])

        for list_field in ("preferred_languages", "preferred_hosters"):
            raw_list = settings.get(list_field)
            if isinstance(raw_list, (list, tuple)):
                cleaned = tuple(str(x).strip().lower() for x in raw_list if str(x).strip())
                if cleaned:
                    updates[list_field] = cleaned

        if "downloader_backend" in settings and settings["downloader_backend"]:
            updates["downloader_backend"] = str(settings["downloader_backend"]).strip().lower()

        if "merger_backend" in settings and settings["merger_backend"]:
            updates["merger_backend"] = str(settings["merger_backend"]).strip().lower()

        if "concurrent_fragments" in settings and settings["concurrent_fragments"] is not None:
            updates["concurrent_fragments"] = int(settings["concurrent_fragments"])

        if "extractor_timeout" in settings and settings["extractor_timeout"] is not None:
            updates["extractor_timeout"] = float(settings["extractor_timeout"])

        return replace(self, **updates) if updates else self


def _resolve_download_dir(raw_dir: str | Path) -> Path:
    text = str(raw_dir).strip()
    path = Path(text)
    if path.is_absolute():
        return path
    return (get_runtime_base_dir() / path).resolve()


def sanitize_filename(name: str) -> str:
    """Replace Windows/POSIX-invalid filename characters and collapse whitespace."""
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", name or "")
    return " ".join(cleaned.split()).rstrip(". ")


def _parse_episode_number(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _episode_tag_and_season_folder(item: dict[str, Any]) -> tuple[str, str]:
    season_key = str(item.get("seasonKey") or item.get("season") or "").strip()
    season_label = str(item.get("seasonLabel") or "").strip()
    ep_num = _parse_episode_number(item.get("episode"))
    season_lower = season_key.lower()

    if season_lower in {"0", "filme", "movies"}:
        tag = f"Movie_{ep_num:02d}" if ep_num is not None else "Movie"
        folder = "Movies"
    elif season_key.isdigit():
        season_num = int(season_key)
        tag = f"S{season_num:02d}E{ep_num:02d}" if ep_num is not None else f"S{season_num:02d}"
        folder = f"Season {season_num}"
    else:
        tag = f"E{ep_num:02d}" if ep_num is not None else season_key
        folder = season_label or season_key

    return tag, sanitize_filename(folder)


def build_episode_output_path(
    item: dict[str, Any] | None,
    config: AppConfig,
) -> Path:
    """Build the final ``.mkv`` output path for an episode item."""
    download_dir = Path(config.download_dir)
    if not item:
        return download_dir / "episode.mkv"

    series_name = str(item.get("anime") or item.get("slug") or "").strip()
    tag, season_folder = _episode_tag_and_season_folder(item)
    ep_title = str(item.get("title_de") or item.get("title_en") or "").strip()

    parts = [part for part in (series_name, tag, ep_title) if part]
    stem = sanitize_filename(" - ".join(parts)) or "episode"

    if config.organize_folders and series_name:
        safe_series = sanitize_filename(series_name)
        if safe_series and season_folder:
            return download_dir / safe_series / season_folder / f"{stem}.mkv"
        if safe_series:
            return download_dir / safe_series / f"{stem}.mkv"

    return download_dir / f"{stem}.mkv"
