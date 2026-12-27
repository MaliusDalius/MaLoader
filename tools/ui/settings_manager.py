"""Thread-safe validation and state for UI download/processing settings."""

from __future__ import annotations

import copy
import math
import os
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from i18n import AppValueError

VALID_LANGUAGE_CODES = (
    "ger-dub",
    "eng-dub",
    "jap-dub",
    "ger-sub",
    "eng-sub",
    "eng-ger-sub",
)
VALID_DOWNLOADER_BACKENDS = ("auto", "yt-dlp", "ffmpeg")
VALID_MERGER_BACKENDS = ("auto", "mkvmerge", "ffmpeg")

_HOSTER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_BOOL_FIELDS = (
    "organize_folders",
    "download_all_languages",
    "merge_languages",
    "deduplicate_audio_languages",
    "extractor_headless",
    "overwrite",
    "keep_temp_files",
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "download_dir": "downloads",
    "organize_folders": True,
    "preferred_languages": ["ger-dub", "eng-dub", "ger-sub", "eng-sub", "jap-dub"],
    "download_all_languages": False,
    "merge_languages": True,
    "deduplicate_audio_languages": True,
    "preferred_hosters": [
        "voe",
        "vidmoly",
        "filemoon",
        "vidoza",
        "doodstream",
        "streamtape",
        "luluvdo",
        "speedfiles",
    ],
    "downloader_backend": "auto",
    "concurrent_fragments": 4,
    "merger_backend": "auto",
    "extractor_timeout": 20.0,
    "extractor_headless": True,
    "overwrite": True,
    "keep_temp_files": False,
}


def _validate_choice(raw: Any, field: str, allowed: tuple[str, ...]) -> str:
    if not isinstance(raw, str):
        raise AppValueError(
            "errors.settings.choice_not_str",
            f"Setting '{field}' must be a string.",
            {"field": field},
        )
    val = raw.strip().lower()
    if val not in allowed:
        allowed_str = ", ".join(allowed)
        raise AppValueError(
            "errors.settings.invalid_choice",
            f"Invalid value '{raw}' for '{field}'. Allowed: {allowed_str}.",
            {"value": raw, "field": field, "allowed": allowed_str},
        )
    return val


def _validate_str_list(
    raw: Any,
    field: str,
    *,
    allow_tuple: bool,
    empty_code: str,
    empty_msg: str,
    check_item: Callable[[str], str],
) -> list[str]:
    if not isinstance(raw, (list, tuple) if allow_tuple else list):
        raise AppValueError(
            "errors.settings.list_invalid",
            f"Field '{field}' must be a list.",
            {"field": field},
        )
    out: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, str):
            raise AppValueError(
                "errors.settings.list_item_not_str",
                f"Each entry in '{field}' must be a string.",
                {"field": field},
            )
        val = check_item(entry)
        if val not in seen:
            seen.add(val)
            out.append(val)
    if not out:
        raise AppValueError(empty_code, empty_msg)
    return out


def validate_settings_payload(
    payload: Any,
    *,
    base: dict[str, Any] | None = None,
    allow_unknown: bool = False,
    allow_pathlike: bool = False,
) -> dict[str, Any]:
    """Merge and validate a settings dict on top of ``base``."""
    if not isinstance(payload, dict):
        raise AppValueError(
            "errors.settings.expected_object",
            "Expected a JSON object with settings.",
        )

    if not allow_unknown:
        unknown = sorted(set(payload) - set(DEFAULT_SETTINGS))
        if unknown:
            keys_str = ", ".join(unknown)
            raise AppValueError(
                "errors.settings.unknown_keys",
                f"Unknown setting(s): {keys_str}.",
                {"keys": keys_str},
            )

    result = copy.deepcopy(DEFAULT_SETTINGS if base is None else base)

    if "download_dir" in payload:
        raw_dir = payload["download_dir"]
        if allow_pathlike and isinstance(raw_dir, os.PathLike):
            raw_dir = os.fspath(raw_dir)
        if not isinstance(raw_dir, str):
            raise AppValueError(
                "errors.settings.download_dir_not_str",
                "Output folder ('download_dir') must be a string.",
            )
        cleaned = raw_dir.strip()
        if not cleaned or "\x00" in cleaned:
            raise AppValueError(
                "errors.settings.download_dir_invalid",
                "Output folder ('download_dir') is empty or contains invalid characters.",
            )
        result["download_dir"] = cleaned

    for field in _BOOL_FIELDS:
        if field in payload:
            if not isinstance(payload[field], bool):
                raise AppValueError(
                    "errors.settings.bool_invalid",
                    f"Setting '{field}' must be a boolean (true/false).",
                    {"field": field},
                )
            result[field] = payload[field]

    if "preferred_languages" in payload:
        valid_langs = set(VALID_LANGUAGE_CODES)
        allowed_langs_str = ", ".join(VALID_LANGUAGE_CODES)

        def _check_lang(entry: str) -> str:
            code = entry.strip().lower()
            if code not in valid_langs:
                raise AppValueError(
                    "errors.settings.invalid_language",
                    f"Invalid language code '{entry}'. Allowed: {allowed_langs_str}.",
                    {"code": entry, "allowed": allowed_langs_str},
                )
            return code

        result["preferred_languages"] = _validate_str_list(
            payload["preferred_languages"],
            "preferred_languages",
            allow_tuple=allow_pathlike,
            empty_code="errors.settings.languages_empty",
            empty_msg="At least one preferred language must be selected.",
            check_item=_check_lang,
        )

    if "preferred_hosters" in payload:
        def _check_hoster(entry: str) -> str:
            name = entry.strip().lower()
            if not name or not _HOSTER_RE.fullmatch(name):
                raise AppValueError(
                    "errors.settings.invalid_hoster",
                    f"Invalid hoster name '{entry}'. Allowed: lowercase letters, digits, '.', '_', and '-'.",
                    {"name": entry},
                )
            return name

        result["preferred_hosters"] = _validate_str_list(
            payload["preferred_hosters"],
            "preferred_hosters",
            allow_tuple=allow_pathlike,
            empty_code="errors.settings.hosters_empty",
            empty_msg="At least one hoster must be present in 'preferred_hosters'.",
            check_item=_check_hoster,
        )

    if "downloader_backend" in payload:
        result["downloader_backend"] = _validate_choice(
            payload["downloader_backend"],
            "downloader_backend",
            VALID_DOWNLOADER_BACKENDS,
        )

    if "merger_backend" in payload:
        result["merger_backend"] = _validate_choice(
            payload["merger_backend"],
            "merger_backend",
            VALID_MERGER_BACKENDS,
        )

    if "concurrent_fragments" in payload:
        frag = payload["concurrent_fragments"]
        if isinstance(frag, bool) or not isinstance(frag, int) or not (1 <= frag <= 16):
            raise AppValueError(
                "errors.settings.invalid_fragments",
                "Parallel fragments ('concurrent_fragments') must be an integer from 1 to 16.",
            )
        result["concurrent_fragments"] = frag

    if "extractor_timeout" in payload:
        timeout = payload["extractor_timeout"]
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise AppValueError(
                "errors.settings.timeout_not_number",
                "Extractor timeout ('extractor_timeout') must be a number.",
            )
        val = float(timeout)
        if not math.isfinite(val) or not (3.0 <= val <= 120.0):
            raise AppValueError(
                "errors.settings.invalid_timeout",
                "Extractor timeout ('extractor_timeout') must be between 3.0 and 120.0 seconds.",
            )
        result["extractor_timeout"] = val

    return result


class SettingsManager:
    """Thread-safe container for active settings with optional change callback."""

    def __init__(
        self,
        initial_settings: dict[str, Any] | None = None,
        on_change: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        base = (
            DEFAULT_SETTINGS
            if initial_settings is None
            else validate_settings_payload(
                initial_settings,
                base=DEFAULT_SETTINGS,
                allow_unknown=True,
                allow_pathlike=True,
            )
        )
        self._defaults = copy.deepcopy(base)
        self._current = copy.deepcopy(base)
        self._on_change = on_change

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._current)

    def defaults(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._defaults)

    def _commit(self, candidate: dict[str, Any]) -> dict[str, Any]:
        committed = candidate
        if self._on_change is not None:
            returned = self._on_change(copy.deepcopy(candidate))
            if returned is not None:
                if not isinstance(returned, dict):
                    raise AppValueError(
                        "errors.settings.invalid_callback_return",
                        "Return value of on_settings_change must be a dict or None.",
                    )
                committed = validate_settings_payload(
                    returned,
                    base=candidate,
                    allow_unknown=True,
                    allow_pathlike=True,
                )
        self._current = copy.deepcopy(committed)
        return copy.deepcopy(self._current)

    def update(self, payload: Any) -> dict[str, Any]:
        with self._lock:
            candidate = validate_settings_payload(payload, base=self._current)
            return self._commit(candidate)

    def reset(self) -> dict[str, Any]:
        with self._lock:
            return self._commit(copy.deepcopy(self._defaults))
