from __future__ import annotations

import copy
import math
import os
import re
import threading
from collections.abc import Callable
from typing import Any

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


def _validate_choice(raw: Any, label: str, field: str, allowed: tuple[str, ...]) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{label} ('{field}') muss eine Zeichenkette sein.")
    val = raw.strip().lower()
    if val not in allowed:
        raise ValueError(f"Ungültiges {label} '{raw}'. Erlaubt sind: {', '.join(allowed)}.")
    return val


def _validate_str_list(
    raw: Any,
    label: str,
    field: str,
    *,
    allow_tuple: bool,
    empty_msg: str,
    check_item: Callable[[str], str],
) -> list[str]:
    if not isinstance(raw, (list, tuple) if allow_tuple else list):
        raise ValueError(f"{label} ('{field}') müssen eine Liste sein.")
    out: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, str):
            raise ValueError(f"Jeder Eintrag in '{field}' muss eine Zeichenkette sein.")
        val = check_item(entry)
        if val not in seen:
            seen.add(val)
            out.append(val)
    if not out:
        raise ValueError(empty_msg)
    return out


def validate_settings_payload(
    payload: Any,
    *,
    base: dict[str, Any] | None = None,
    allow_unknown: bool = False,
    allow_pathlike: bool = False,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Erwartet wird ein JSON-Objekt mit Einstellungen.")

    if not allow_unknown:
        unknown = sorted(set(payload) - set(DEFAULT_SETTINGS))
        if unknown:
            raise ValueError(f"Unbekannte Einstellung(en): {', '.join(unknown)}.")

    result = copy.deepcopy(DEFAULT_SETTINGS if base is None else base)

    if "download_dir" in payload:
        raw_dir = payload["download_dir"]
        if allow_pathlike and isinstance(raw_dir, os.PathLike):
            raw_dir = os.fspath(raw_dir)
        if not isinstance(raw_dir, str):
            raise ValueError("Zielordner ('download_dir') muss eine Zeichenkette sein.")
        cleaned = raw_dir.strip()
        if not cleaned or "\x00" in cleaned:
            raise ValueError("Zielordner ('download_dir') ist leer oder enthält ungültige Zeichen.")
        result["download_dir"] = cleaned

    for field in _BOOL_FIELDS:
        if field in payload:
            if not isinstance(payload[field], bool):
                raise ValueError(f"Einstellung '{field}' muss ein Wahrheitswert (true/false) sein.")
            result[field] = payload[field]

    if "preferred_languages" in payload:
        valid_langs = set(VALID_LANGUAGE_CODES)

        def _check_lang(entry: str) -> str:
            code = entry.strip().lower()
            if code not in valid_langs:
                raise ValueError(
                    f"Ungültiger Sprachcode '{entry}'. Erlaubt sind: {', '.join(VALID_LANGUAGE_CODES)}."
                )
            return code

        result["preferred_languages"] = _validate_str_list(
            payload["preferred_languages"],
            "Bevorzugte Sprachen",
            "preferred_languages",
            allow_tuple=allow_pathlike,
            empty_msg="Mindestens eine bevorzugte Sprache muss ausgewählt sein.",
            check_item=_check_lang,
        )

    if "preferred_hosters" in payload:
        def _check_hoster(entry: str) -> str:
            name = entry.strip().lower()
            if not name or not _HOSTER_RE.fullmatch(name):
                raise ValueError(
                    f"Ungültiger Hoster-Name '{entry}'. Erlaubt sind Kleinbuchstaben, Ziffern, '.', '_' und '-'."
                )
            return name

        result["preferred_hosters"] = _validate_str_list(
            payload["preferred_hosters"],
            "Bevorzugte Hoster",
            "preferred_hosters",
            allow_tuple=allow_pathlike,
            empty_msg="Mindestens ein Hoster muss in 'preferred_hosters' vorhanden sein.",
            check_item=_check_hoster,
        )

    if "downloader_backend" in payload:
        result["downloader_backend"] = _validate_choice(
            payload["downloader_backend"],
            "Downloader-Backend",
            "downloader_backend",
            VALID_DOWNLOADER_BACKENDS,
        )

    if "merger_backend" in payload:
        result["merger_backend"] = _validate_choice(
            payload["merger_backend"],
            "Merger-Backend",
            "merger_backend",
            VALID_MERGER_BACKENDS,
        )

    if "concurrent_fragments" in payload:
        frag = payload["concurrent_fragments"]
        if isinstance(frag, bool) or not isinstance(frag, int) or not (1 <= frag <= 16):
            raise ValueError("Parallele Fragmente ('concurrent_fragments') müssen eine Ganzzahl von 1 bis 16 sein.")
        result["concurrent_fragments"] = frag

    if "extractor_timeout" in payload:
        timeout = payload["extractor_timeout"]
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError("Extractor-Timeout ('extractor_timeout') muss eine Zahl sein.")
        val = float(timeout)
        if not math.isfinite(val) or not (3.0 <= val <= 120.0):
            raise ValueError("Extractor-Timeout ('extractor_timeout') muss zwischen 3.0 und 120.0 Sekunden liegen.")
        result["extractor_timeout"] = val

    return result


class SettingsManager:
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
                    raise ValueError("Rückgabewert von on_settings_change muss ein dict oder None sein.")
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
