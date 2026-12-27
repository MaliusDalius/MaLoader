"""Central i18n helper and structured AppError exception for MaLoader."""

from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_LANG = "en"
SUPPORTED_LANGS: tuple[str, ...] = ("en", "de")


def _resolve_locales_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            frozen_dir = Path(meipass) / "locales"
            if frozen_dir.is_dir():
                return frozen_dir
    pkg_dir = Path(__file__).resolve().parent / "locales"
    if pkg_dir.is_dir():
        return pkg_dir
    shared_dir = Path(sys.prefix) / "share" / "maloader" / "locales"
    if shared_dir.is_dir():
        return shared_dir
    return pkg_dir


LOCALES_DIR = _resolve_locales_dir()


def normalize_lang(lang: str | None) -> str:
    """Normalize a locale tag (e.g. 'de-DE') to a supported language code, defaulting to 'en'."""
    if not lang or not isinstance(lang, str):
        return DEFAULT_LANG
    cleaned = lang.strip().lower().replace("_", "-")
    primary = cleaned.split("-", 1)[0]
    if primary in SUPPORTED_LANGS:
        return primary
    return DEFAULT_LANG


@lru_cache(maxsize=8)
def load_locale(lang: str) -> dict[str, str]:
    """Load raw translation strings from ``locales/<lang>.json``."""
    code = normalize_lang(lang)
    path = LOCALES_DIR / f"{code}.json"
    if not path.is_file():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def get_catalog(lang: str | None = None) -> dict[str, str]:
    """Return a complete translation dict with English fallback for any missing keys."""
    code = normalize_lang(lang)
    base = dict(load_locale(DEFAULT_LANG))
    if code != DEFAULT_LANG:
        base.update(load_locale(code))
    return base


class _SafeFormatDict(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def t(key: str, lang: str | None = None, **kwargs: Any) -> str:
    """Translate ``key`` in ``lang`` falling back to English and then the raw key."""
    code = normalize_lang(lang)
    template = load_locale(code).get(key)
    if template is None and code != DEFAULT_LANG:
        template = load_locale(DEFAULT_LANG).get(key)
    if template is None:
        return key
    if not kwargs:
        return template
    try:
        return template.format_map(_SafeFormatDict(kwargs))
    except Exception:
        return template


class AppError(Exception):
    """Structured error separating English log messages from localized UI keys."""

    def __init__(
        self,
        code: str,
        message: str,
        params: dict[str, Any] | None = None,
        *,
        http_status: int = 400,
        error_type: str = "invalid_request",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.params: dict[str, Any] = dict(params) if params else {}
        self.http_status = http_status
        self.error_type = error_type

    def localize(self, lang: str | None = None) -> str:
        return t(self.code, lang=lang, **self.params)


class AppValueError(AppError, ValueError):
    """AppError subclass compatible with ``except ValueError`` handlers."""

    def __init__(
        self,
        code: str,
        message: str,
        params: dict[str, Any] | None = None,
        *,
        http_status: int = 400,
        error_type: str = "invalid_request",
    ) -> None:
        AppError.__init__(
            self,
            code,
            message,
            params,
            http_status=http_status,
            error_type=error_type,
        )
