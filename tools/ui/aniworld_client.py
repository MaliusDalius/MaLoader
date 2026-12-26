from __future__ import annotations

import html
import re
import sys
import threading
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from i18n import AppError, AppValueError

DEFAULT_BASE_URL = "https://aniworld.to"
DEFAULT_TIMEOUT: tuple[int, int] = (8, 15)

_SLUG_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_SEASON_NUM_RE = re.compile(r"^(0|[1-9]\d*)$")
_MEDIA_QUERY_RE = re.compile(r"^format=(jpg|jpeg|png|webp|avif)$")
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_MODERN_CAT_RE = re.compile(r"^/anime/([a-zA-Z0-9._-]+)/?$")
_LEGACY_CAT_RE = re.compile(r"^/anime/stream/([a-zA-Z0-9._-]+)/?$")

_LANG_PRESETS: dict[str, tuple[str, str, str | None, str]] = {
    "ger-dub": ("GerDub", "German", None, "dub"),
    "ger-sub": ("GerSub", "Japanese", "German", "sub"),
    "eng-sub": ("EngSub", "Japanese", "English", "sub"),
    "eng-dub": ("EngDub", "English", None, "dub"),
    "eng-ger-sub": ("Eng/GerSub", "English", "German", "sub"),
    "jap-dub": ("JapDub", "Japanese", None, "dub"),
}
_LANG_ORDER = {code: idx for idx, code in enumerate(_LANG_PRESETS)}

_CHIP_MAP = {
    ("german", True, False): "ger-dub",
    ("german", False, True): "ger-sub",
    ("english", False, True): "eng-sub",
    ("english", True, False): "eng-dub",
    ("japanese", True, False): "jap-dub",
}
_LEGACY_FILE_MAP = {
    "english-german.svg": "eng-ger-sub",
    "japanese-german.svg": "ger-sub",
    "japanese-english.svg": "eng-sub",
    "german.svg": "ger-dub",
    "english.svg": "eng-dub",
}
_LEGACY_KEY_MAP = {"1": "ger-dub", "2": "eng-sub", "3": "ger-sub", "4": "eng-dub"}

_CHALLENGE_MARKERS = (
    "cf-browser-verification",
    "cf-challenge",
    "challenge-platform",
    "just a moment...",
    "attention required! | cloudflare",
    "g-recaptcha",
    "h-captcha",
    "ddos-guard",
)


class AniworldError(AppError):
    """Base structured error for AniWorld client operations."""

    default_code = "errors.aniworld.network"
    default_http_status = 502
    default_error_type = "network_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        params: dict[str, Any] | None = None,
        http_status: int | None = None,
        error_type: str | None = None,
    ) -> None:
        super().__init__(
            code or self.default_code,
            message,
            params,
            http_status=self.default_http_status if http_status is None else http_status,
            error_type=error_type or self.default_error_type,
        )


class AniworldBlockedError(AniworldError):
    default_code = "errors.aniworld.blocked"
    default_http_status = 503
    default_error_type = "blocked"


class AniworldNotFoundError(AniworldError):
    default_code = "errors.aniworld.not_found"
    default_http_status = 404
    default_error_type = "not_found"


class AniworldNetworkError(AniworldError):
    default_code = "errors.aniworld.network"
    default_http_status = 502
    default_error_type = "network_error"


def _lang(code: str) -> dict[str, Any]:
    label, audio, sub, category = _LANG_PRESETS[code]
    return {"code": code, "label": label, "audio": audio, "sub": sub, "category": category}


def _clean(parts: list[str] | str) -> str:
    text = "".join(parts) if isinstance(parts, list) else parts
    return _WS_RE.sub(" ", text).strip()


def _classes(attrs: dict[str, str]) -> set[str]:
    return set(attrs.get("class", "").split())


def normalize_base_url(base_url: str | None) -> str:
    if base_url is None or not base_url.strip():
        return DEFAULT_BASE_URL
    parsed = urlparse(base_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppValueError(
            "errors.validation.invalid_base_url",
            "Invalid base URL. Expected an http:// or https:// URL.",
        )
    if parsed.username or parsed.password:
        raise AppValueError(
            "errors.validation.base_url_credentials",
            "Base URL must not contain credentials.",
        )
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"


def validate_slug(slug: str) -> str:
    cleaned = (slug or "").strip()
    if not cleaned or not _SLUG_RE.fullmatch(cleaned) or cleaned in {".", "..", "stream"}:
        raise AppValueError(
            "errors.validation.invalid_slug",
            "Invalid anime slug.",
        )
    return cleaned


def validate_season_key(season_key: str) -> str:
    cleaned = (season_key or "").strip().lower()
    if cleaned == "filme" or _SEASON_NUM_RE.fullmatch(cleaned):
        return cleaned
    raise AppValueError(
        "errors.validation.invalid_season_key",
        "Invalid season identifier (expected a number or 'filme').",
    )


def validate_cover_path(path: str) -> str:
    cleaned = (path or "").strip()
    if (
        not cleaned
        or ".." in cleaned
        or "\\" in cleaned
        or "@" in cleaned
        or "//" in cleaned
        or any(ch.isspace() for ch in cleaned)
    ):
        raise AppValueError(
            "errors.validation.invalid_cover_path",
            "Invalid cover path.",
        )
    parsed = urlparse(cleaned)
    if parsed.scheme or parsed.netloc:
        raise AppValueError(
            "errors.validation.cover_must_be_relative",
            "Cover path must be relative.",
        )
    if parsed.path.startswith("/media/images/"):
        if parsed.query and not _MEDIA_QUERY_RE.fullmatch(parsed.query):
            raise AppValueError(
                "errors.validation.invalid_cover_query",
                "Invalid cover query parameter.",
            )
        return f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    if parsed.path.startswith("/public/"):
        if parsed.query:
            raise AppValueError(
                "errors.validation.invalid_cover_query",
                "Invalid cover query parameter.",
            )
        return parsed.path
    raise AppValueError(
        "errors.validation.cover_invalid_prefix",
        "Cover path must start with /media/images/ or /public/.",
    )


class TTLCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Any:
        now = time.monotonic()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                self._data.pop(key, None)
                return None
            return value

    def set(self, key: Any, value: Any, ttl_seconds: float) -> None:
        with self._lock:
            self._data[key] = (time.monotonic() + max(0.0, ttl_seconds), value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


def detect_challenge(status_code: int, body: str) -> bool:
    lower = (body or "").lower()
    if any(m in lower for m in _CHALLENGE_MARKERS):
        return True
    return status_code in {403, 503, 429} and ("cloudflare" in lower or "captcha" in lower)


def strip_html(text: str) -> str:
    return _clean(html.unescape(_TAG_RE.sub(" ", text))) if text else ""


def _split_alt_titles(raw: str, main_title: str = "") -> list[str]:
    if not raw:
        return []
    seen = {main_title.strip().lower()} if main_title.strip() else set()
    out: list[str] = []
    for part in re.split(r"\s*[,;|]\s*", strip_html(raw)):
        cleaned = part.strip()
        low = cleaned.lower()
        if cleaned and low not in seen:
            seen.add(low)
            out.append(cleaned)
    return out


def normalize_lang_chip(flag_id: str = "", title: str = "", mode: str = "") -> dict[str, Any] | None:
    flag = (flag_id or "").strip().lower().lstrip("#").removeprefix("icon-flag-")
    title_c = strip_html(title)
    title_l = title_c.lower()
    mode_l = strip_html(mode).lower()
    is_dub, is_sub = "dub" in mode_l, "sub" in mode_l

    if not flag:
        for needles, name in (
            (("deutsch", "german"), "german"),
            (("englisch", "english"), "english"),
            (("japanisch", "japanese"), "japanese"),
        ):
            if any(n in title_l for n in needles):
                flag = name
                break

    preset = _CHIP_MAP.get((flag, is_dub, is_sub))
    if preset:
        return _lang(preset)

    base = title_c or flag
    if not base:
        return None
    suffix = "Dub" if is_dub else ("Sub" if is_sub else "")
    label = f"{base}{suffix}" if suffix and suffix.lower() not in base.lower() else base
    code = re.sub(r"[^a-z0-9]+", "-", f"{flag or base}-{mode_l}".lower()).strip("-") or "unknown"
    return {"code": code, "label": label, "audio": "Japanese" if is_sub else base, "sub": base if is_sub else None, "category": "sub" if is_sub else "dub"}


def normalize_language(src: str = "", title: str = "", alt: str = "", lang_key: str = "") -> dict[str, Any] | None:
    src_l = (src or "").strip().lower()
    title_c, alt_c = strip_html(title), strip_html(alt)
    combined = f"{title_c.lower()} {alt_c.lower()}".strip()
    key_c = (lang_key or "").strip()
    filename = src_l.rsplit("/", 1)[-1].split("?", 1)[0] if src_l else ""

    if filename in _LEGACY_FILE_MAP:
        return _lang(_LEGACY_FILE_MAP[filename])

    has_sub_word = "untertitel" in combined or "sub" in combined
    if key_c == "3" or any(w in combined for w in ("deutsche untertitel", "gersub", "jap/ger")):
        return _lang("ger-sub")
    if key_c == "2" or any(w in combined for w in ("englische untertitel", "engsub", "jap/eng")):
        return _lang("eng-sub")
    if key_c == "1" or (not has_sub_word and any(w in combined for w in ("deutsch", "gerdub"))):
        return _lang("ger-dub")
    if key_c == "4" or (not has_sub_word and any(w in combined for w in ("englisch", "english", "engdub"))):
        return _lang("eng-dub")

    stem = filename.removesuffix(".svg") if filename.endswith(".svg") else ""
    label = title_c or alt_c or stem
    if not label:
        return None
    code = re.sub(r"[^a-z0-9]+", "-", (stem or label).lower()).strip("-") or "unknown"
    is_sub = has_sub_word or "-" in stem
    return {"code": code, "label": label, "audio": label, "sub": label if is_sub else None, "category": "sub" if is_sub else "dub"}


def _sort_languages(langs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(langs, key=lambda it: (_LANG_ORDER.get(it["code"], 999), it["label"].lower()))


def _extract_anime_slug(href: str) -> tuple[str | None, bool]:
    if not href:
        return None, False
    path = urlparse(href.strip()).path
    for pattern, is_legacy, blocked in (
        (r"/anime/stream/([a-zA-Z0-9._-]+)(?:/|$)", True, {".", ".."}),
        (r"/anime/([a-zA-Z0-9._-]+)(?:/|$)", False, {".", "..", "stream"}),
    ):
        match = re.search(pattern, path)
        if match:
            slug = match.group(1)
            if _SLUG_RE.fullmatch(slug) and slug not in blocked:
                return slug, is_legacy
    return None, False


def _summary(base: str, slug: str, title: str, is_legacy: bool, alt_titles: list[str] | None = None, description: str = "", **extra: Any) -> dict[str, Any]:
    prefix = "/anime/stream/" if is_legacy else "/anime/"
    return {
        "slug": slug,
        "title": title or slug,
        "alternative_titles": alt_titles or [],
        "description": description,
        "url": f"{base}{prefix}{slug}",
        **extra,
    }


class _AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            self._current = {k.lower(): (v or "") for k, v in attrs}
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._current is not None:
            self._current["text"] = _clean(self._parts)
            self.anchors.append(self._current)
            self._current = None
            self._parts = []


def _parse_anchors(html_text: str) -> list[dict[str, Any]]:
    parser = _AnchorParser()
    parser.feed(html_text or "")
    parser.close()
    return parser.anchors


def parse_suggest_json(payload: Any, base_url: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("shows"), list):
        return []
    base, results, seen = normalize_base_url(base_url), [], set()
    for entry in payload["shows"]:
        if not isinstance(entry, dict):
            continue
        slug, is_legacy = _extract_anime_slug(str(entry.get("url") or entry.get("link") or ""))
        if not slug or slug in seen:
            continue
        seen.add(slug)
        raw_year = entry.get("year")
        year = str(raw_year).strip() if raw_year not in (None, "", 0) else ""
        poster = str(entry.get("poster") or "").strip()
        cover_path = None
        if poster and _SLUG_RE.fullmatch(poster):
            try:
                cover_path = validate_cover_path(f"/media/images/channel/desktop/{poster}?format=jpg")
            except ValueError:
                pass
        results.append(_summary(
            base, slug, strip_html(str(entry.get("name") or entry.get("title") or "")), is_legacy,
            description=f"Release year: {year}" if year else "", year=year, cover_path=cover_path,
        ))
    return results


def parse_search_json(payload: Any, base_url: str) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and "shows" in payload:
        return parse_suggest_json(payload, base_url)
    if not isinstance(payload, list):
        return []
    base, results, seen = normalize_base_url(base_url), [], set()
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        slug, is_legacy = _extract_anime_slug(str(entry.get("link") or entry.get("url") or ""))
        if not slug or slug in seen:
            continue
        seen.add(slug)
        title = strip_html(str(entry.get("title") or entry.get("name") or "")) or slug
        alts = _split_alt_titles(str(entry.get("alternativeTitle") or entry.get("alternative_title") or ""), title)
        results.append(_summary(base, slug, title, is_legacy, alts, strip_html(str(entry.get("description") or ""))))
    return results


def _parse_anchor_list(html_text: str, base_url: str, *, catalog_only: bool) -> list[dict[str, Any]]:
    base, results, seen = normalize_base_url(base_url), [], set()
    for anchor in _parse_anchors(html_text):
        href = anchor.get("href", "").strip()
        if catalog_only:
            path = urlparse(href).path
            m = _LEGACY_CAT_RE.match(path)
            if m:
                slug, is_legacy = m.group(1), True
            else:
                m = _MODERN_CAT_RE.match(path)
                if not m or m.group(1) == "stream":
                    continue
                slug, is_legacy = m.group(1), False
            if slug in {".", ".."}:
                continue
        else:
            slug, is_legacy = _extract_anime_slug(href)
            if not slug:
                continue
        if slug in seen:
            continue
        seen.add(slug)
        title = anchor.get("text") or strip_html(anchor.get("title", "")) or slug
        alt_raw = anchor.get("data-alternative-title") or anchor.get("data-alternativetitles") or ""
        results.append(_summary(base, slug, title, is_legacy, _split_alt_titles(alt_raw, title)))
    return results


def parse_search_html(html_text: str, base_url: str) -> list[dict[str, Any]]:
    return _parse_anchor_list(html_text, base_url, catalog_only=False)


def parse_catalog_html(html_text: str, base_url: str) -> list[dict[str, Any]]:
    return _parse_anchor_list(html_text, base_url, catalog_only=True)


class _EpisodesTableParser(HTMLParser):
    def __init__(self, slug: str, season_key: str) -> None:
        super().__init__(convert_charrefs=True)
        self.slug = slug
        self.season_key = season_key
        self.ep_url_re = re.compile(
            rf"/anime/(?:stream/)?{re.escape(slug)}/(?:staffel-\d+|filme)/(?:episode|film)-(\d+)",
            re.IGNORECASE,
        )
        self.rows: list[dict[str, Any]] = []
        self._table_depth = 0
        self._table_mode = ""
        self._in_row = False
        self._reset_row()

    def _reset_row(self, attr_dict: dict[str, str] | None = None, classes: set[str] | None = None) -> None:
        attrs = attr_dict or {}
        cls = classes or set()
        self._row_has_marker = bool(attrs.get("data-episode-season-id") or "episode-row" in cls)
        self._row_onclick = attrs.get("onclick", "")
        self._row_links: list[str] = []
        self._row_ep_num_meta = ""
        self._td_count = 0
        self._in_num_cell = self._in_first_cell = self._in_strong = self._in_span = False
        self._num_parts: list[str] = []
        self._first_parts: list[str] = []
        self._strong_parts: list[str] = []
        self._span_parts: list[str] = []
        self._title_parts: list[str] = []
        self._title_depth = self._edit_depth = self._lang_depth = self._chip_depth = 0
        self._legacy_imgs: list[dict[str, str]] = []
        self._row_lang_keys: list[str] = []
        self._chip_mode = self._chip_title = self._chip_flag = ""
        self._chip_in_txt = False
        self._chip_txt: list[str] = []
        self._modern_chips: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        cls = _classes(ad)
        cls_l = {c.lower() for c in cls}

        if t == "table":
            if self._table_depth:
                self._table_depth += 1
            elif "episode-table" in cls:
                self._table_depth, self._table_mode = 1, "modern"
            elif "seasonepisodeslist" in cls_l:
                self._table_depth, self._table_mode = 1, "legacy"
            return
        if not self._table_depth:
            return
        if t == "tr":
            self._in_row = True
            self._reset_row(ad, cls)
            return
        if not self._in_row:
            return
        if ad.get("data-lang-key"):
            self._row_lang_keys.append(ad["data-lang-key"])

        if t in {"th", "td"}:
            self._td_count += 1
            self._in_first_cell = self._in_first_cell or self._td_count == 1
            self._in_num_cell = self._in_num_cell or "episode-number-cell" in cls
            if "episode-title-cell" in cls or "seasonepisodetitle" in cls_l:
                self._title_depth = 1
            elif self._title_depth:
                self._title_depth += 1
            if "episode-language-cell" in cls:
                self._lang_depth = 1
            elif self._lang_depth:
                self._lang_depth += 1
            if "editfunctions" in cls_l:
                self._edit_depth = 1
            elif self._edit_depth:
                self._edit_depth += 1
            return

        if self._title_depth:
            if t in {"div", "p"}:
                self._title_depth += 1
            elif t in {"strong", "b"}:
                self._in_strong = True
            elif t == "span":
                self._in_span = True

        if self._lang_depth:
            if t == "span" and "lang-chip" in cls:
                self._chip_depth = 1
                self._chip_mode = "dub" if "lang-chip--dub" in cls else ("sub" if "lang-chip--sub" in cls else "")
                self._chip_title = self._chip_flag = ""
                self._chip_in_txt, self._chip_txt = False, []
            elif self._chip_depth:
                if t == "span":
                    self._chip_depth += 1
                    self._chip_in_txt = self._chip_in_txt or "lang-chip__txt" in cls
                elif t == "svg" and ad.get("title"):
                    self._chip_title = ad["title"]
                elif t == "use" and (ad.get("href") or ad.get("xlink:href")):
                    self._chip_flag = ad.get("href") or ad.get("xlink:href") or ""
            return

        if self._edit_depth and t in {"div", "p", "a"}:
            self._edit_depth += 1
        if t == "meta" and ad.get("itemprop") == "episodeNumber":
            self._row_ep_num_meta = ad.get("content", "")
        elif t == "a" and ad.get("href"):
            self._row_links.append(ad["href"])
        elif t == "img" and self._table_mode == "legacy":
            src_l = (ad.get("src") or ad.get("data-src") or "").lower()
            if self._edit_depth or "flag" in cls or ".svg" in src_l:
                self._legacy_imgs.append(ad)

    def handle_data(self, data: str) -> None:
        if not self._in_row:
            return
        if self._in_first_cell:
            self._first_parts.append(data)
        if self._in_num_cell:
            self._num_parts.append(data)
        if self._title_depth:
            self._title_parts.append(data)
            if self._in_strong:
                self._strong_parts.append(data)
            if self._in_span:
                self._span_parts.append(data)
        if self._chip_depth and self._chip_in_txt:
            self._chip_txt.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if not self._table_depth:
            return
        if t == "table":
            self._table_depth -= 1
            return
        if not self._in_row:
            return

        if self._chip_depth and t == "span":
            self._chip_in_txt = False
            self._chip_depth -= 1
            if not self._chip_depth:
                self._modern_chips.append({"flag_id": self._chip_flag, "title": self._chip_title, "mode": self._chip_mode or "".join(self._chip_txt)})
        if self._lang_depth and t in {"td", "th"}:
            self._lang_depth -= 1
        if self._edit_depth and t in {"td", "th", "div", "p", "a"}:
            self._edit_depth -= 1
        if self._title_depth:
            if t in {"strong", "b"}:
                self._in_strong = False
            elif t == "span":
                self._in_span = False
            elif t in {"td", "th", "div", "p"}:
                self._title_depth -= 1
        if t in {"th", "td"}:
            self._in_num_cell = self._in_first_cell = False
        if t == "tr":
            self._finalize_row()
            self._in_row = False

    def _finalize_row(self) -> None:
        candidates = list(self._row_links)
        if self._row_onclick:
            m = re.search(r"['\"]([^'\"]+)['\"]", self._row_onclick)
            if m:
                candidates.insert(0, m.group(1))

        matched_href, ep_num = "", None
        for href in candidates:
            path = urlparse(href).path
            m = self.ep_url_re.search(path)
            if m:
                matched_href, ep_num = path, int(m.group(1))
                break

        if not matched_href and not self._row_has_marker:
            return
        if ep_num is None:
            for raw in ("".join(self._num_parts), self._row_ep_num_meta, "".join(self._first_parts)):
                m = re.search(r"\d+", raw or "")
                if m:
                    ep_num = int(m.group(0))
                    break
        if ep_num is None:
            return

        title_de, title_en, full = _clean(self._strong_parts), _clean(self._span_parts), _clean(self._title_parts)
        if not title_de and title_en:
            title_de, title_en = title_en, ""
        elif not title_de and full:
            title_de = full
        if not title_de:
            title_de = f"Movie {ep_num}" if self.season_key in {"filme", "0"} else f"Episode {ep_num}"
        if title_en and title_en.lower() == title_de.lower():
            title_en = ""

        langs: dict[str, dict[str, Any]] = {}
        for chip in self._modern_chips:
            lang = normalize_lang_chip(chip["flag_id"], chip["title"], chip["mode"])
            if lang and lang["code"] not in langs:
                langs[lang["code"]] = lang
        for img in self._legacy_imgs:
            lang = normalize_language(img.get("src") or img.get("data-src") or "", img.get("title") or "", img.get("alt") or "")
            if lang and lang["code"] not in langs:
                langs[lang["code"]] = lang
        for key in self._row_lang_keys:
            lang = normalize_language(lang_key=key)
            if lang and lang["code"] not in langs:
                langs[lang["code"]] = lang

        self.rows.append({
            "number": ep_num, "title_de": title_de, "title_en": title_en,
            "href": matched_href, "languages": _sort_languages(list(langs.values())),
        })


def parse_episodes_html(html_text: str, slug: str, season_key: str, base_url: str) -> dict[str, Any]:
    base = normalize_base_url(base_url)
    valid_slug, valid_season = validate_slug(slug), validate_season_key(season_key)
    parser = _EpisodesTableParser(valid_slug, valid_season)
    parser.feed(html_text or "")
    parser.close()

    episodes, seen, lang_counts = [], set(), {}
    for row in sorted(parser.rows, key=lambda r: r["number"]):
        if row["number"] in seen:
            continue
        seen.add(row["number"])
        fallback = f"/anime/stream/{valid_slug}/filme/film-{row['number']}" if valid_season == "filme" else f"/anime/{valid_slug}/staffel-{valid_season}/episode-{row['number']}"
        for lang in row["languages"]:
            lang_counts[lang["code"]] = lang_counts.get(lang["code"], 0) + 1
        episodes.append({
            "number": row["number"], "title_de": row["title_de"], "title_en": row["title_en"],
            "url": f"{base}{row['href'] or fallback}", "languages": row["languages"],
        })

    return {
        "season": valid_season,
        "label": "Movies" if valid_season in {"filme", "0"} else f"Season {valid_season}",
        "episode_count": len(episodes),
        "language_counts": lang_counts,
        "episodes": episodes,
    }


class _SeriesPageParser(HTMLParser):
    def __init__(self, slug: str) -> None:
        super().__init__(convert_charrefs=True)
        self.season_re = re.compile(rf"^/anime/(stream/)?{re.escape(slug)}/staffel-(\d+)/?$")
        self.filme_re = re.compile(rf"^/anime/(stream/)?{re.escape(slug)}/filme/?$")
        self.title = self._first_h1 = self.description = self.cover_raw = ""
        self.alt_titles_raw: list[str] = []
        self.years_from_meta: list[str] = []
        self.genres: list[str] = []
        self.start_date = self.end_date = self.rating_label = self.canonical_href = ""
        self.rating_value: float | None = None
        self.rating_count: int | None = None
        self.seasons: set[int] = set()
        self.has_staffel_0 = self.has_filme_path = self.saw_modern_links = self.saw_legacy_links = False
        self.active_season: str | None = None

        self._title_depth = self._cover_depth = self._genres_depth = 0
        self._in_h1 = self._h1_is_hero = self._in_desc_body = self._in_legacy_desc = False
        self._in_meta_p = self._in_meta_year = self._in_genre_a = False
        self._in_start = self._in_end = self._in_rval = self._in_rcnt = False
        self._buf: dict[str, list[str]] = {k: [] for k in ("h1", "desc", "ldesc", "year", "genre", "start", "end", "rval", "rcnt")}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        cls = _classes(ad)
        cls_l = {c.lower() for c in cls}

        for key in ("data-alternative-title", "data-alternativetitles"):
            if ad.get(key):
                self.alt_titles_raw.append(ad[key])
        if t == "link" and ad.get("rel", "").lower() == "canonical":
            self.canonical_href = ad.get("href", "")

        if "series-title" in cls:
            self._title_depth = 1
        elif self._title_depth:
            self._title_depth += 1

        if t == "h1":
            self._in_h1, self._buf["h1"] = True, []
            self._h1_is_hero = "series-hero__title" in cls or bool(self._title_depth)
        if "data-desc-body" in ad:
            self._in_desc_body, self._buf["desc"] = True, []
        if "seri_des" in cls:
            if ad.get("data-full-description") and not self.description:
                self.description = strip_html(ad["data-full-description"])
            self._in_legacy_desc, self._buf["ldesc"] = True, []

        if "series-hero__poster" in cls or "seriescoverbox" in cls_l:
            self._cover_depth = 1
        elif self._cover_depth:
            self._cover_depth += 1
        if t == "img" and self._cover_depth and not self.cover_raw:
            cand = ad.get("data-src") or ad.get("src") or ""
            if cand and not cand.startswith("data:"):
                self.cover_raw = cand

        if "series-hero__meta" in cls:
            self._in_meta_p = True
        if "series-hero__likes" in cls and ad.get("title"):
            self.rating_label = strip_html(ad["title"])
        if "genres" in cls or "data-genre-list" in ad:
            self._genres_depth = 1
        elif self._genres_depth:
            self._genres_depth += 1

        ip = ad.get("itemprop", "")
        if ip == "startDate":
            self._in_start, self._buf["start"] = True, []
        elif ip == "endDate":
            self._in_end, self._buf["end"] = True, []
        elif ip == "ratingValue":
            if ad.get("content"):
                self._set_rval(ad["content"])
            else:
                self._in_rval, self._buf["rval"] = True, []
        elif ip == "ratingCount":
            if ad.get("content"):
                self._set_rcnt(ad["content"])
            else:
                self._in_rcnt, self._buf["rcnt"] = True, []

        if t == "a":
            path = urlparse(ad.get("href", "")).path
            if self._in_meta_p and path.startswith("/jahr/"):
                self._in_meta_year, self._buf["year"] = True, []
            if "lang-chip" not in cls and (self._genres_depth or "/genre/" in path):
                self._in_genre_a, self._buf["genre"] = True, []
            sm = self.season_re.match(path)
            if sm:
                self.saw_legacy_links |= bool(sm.group(1))
                self.saw_modern_links |= not sm.group(1)
                num = int(sm.group(2))
                if num == 0:
                    self.has_staffel_0 = True
                else:
                    self.seasons.add(num)
                if "active" in cls and self.active_season is None:
                    self.active_season = str(num)
            else:
                fm = self.filme_re.match(path)
                if fm:
                    self.saw_legacy_links |= bool(fm.group(1))
                    self.saw_modern_links |= not fm.group(1)
                    self.has_filme_path = True
                    if "active" in cls and self.active_season is None:
                        self.active_season = "filme"

    def handle_data(self, data: str) -> None:
        for flag, key in (
            (self._in_h1, "h1"), (self._in_desc_body, "desc"), (self._in_legacy_desc, "ldesc"),
            (self._in_meta_year, "year"), (self._in_genre_a, "genre"),
            (self._in_start, "start"), (self._in_end, "end"),
            (self._in_rval, "rval"), (self._in_rcnt, "rcnt"),
        ):
            if flag:
                self._buf[key].append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "h1" and self._in_h1:
            txt = _clean(self._buf["h1"])
            if txt:
                if self._h1_is_hero and not self.title:
                    self.title = txt
                elif not self._first_h1:
                    self._first_h1 = txt
            self._in_h1 = self._h1_is_hero = False
        if self._title_depth:
            self._title_depth -= 1
        if self._in_desc_body and t == "span":
            if txt := _clean(self._buf["desc"]):
                self.description = txt
            self._in_desc_body = False
        if self._in_legacy_desc and t in {"p", "div", "span"}:
            if not self.description:
                self.description = _clean(self._buf["ldesc"])
            self._in_legacy_desc = False
        if self._cover_depth:
            self._cover_depth -= 1
        if t == "a" and self._in_meta_year:
            if (y := _clean(self._buf["year"])) and y not in self.years_from_meta:
                self.years_from_meta.append(y)
            self._in_meta_year = False
        if t == "p":
            self._in_meta_p = False
        if t == "a" and self._in_genre_a:
            if (g := _clean(self._buf["genre"])) and g not in self.genres:
                self.genres.append(g)
            self._in_genre_a = False
        if self._genres_depth:
            self._genres_depth -= 1
        if self._in_start:
            self.start_date, self._in_start = _clean(self._buf["start"]), False
        if self._in_end:
            self.end_date, self._in_end = _clean(self._buf["end"]), False
        if self._in_rval:
            self._set_rval("".join(self._buf["rval"]))
            self._in_rval = False
        if self._in_rcnt:
            self._set_rcnt("".join(self._buf["rcnt"]))
            self._in_rcnt = False

    def _set_rval(self, raw: str) -> None:
        try:
            self.rating_value = float(raw.strip().replace(",", "."))
        except ValueError:
            pass

    def _set_rcnt(self, raw: str) -> None:
        digits = re.sub(r"[^\d]", "", raw or "")
        if digits:
            self.rating_count = int(digits)


def _normalize_cover_path(raw_cover: str, base_url: str) -> str | None:
    if not raw_cover:
        return None
    cleaned = raw_cover.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme in {"http", "https"}:
        if parsed.netloc.lower() != urlparse(base_url).netloc.lower():
            return None
        candidate = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    else:
        candidate = cleaned
    if not candidate.startswith("/"):
        candidate = "/" + candidate
    try:
        return validate_cover_path(candidate)
    except ValueError:
        return None


def parse_series_html(html_text: str, slug: str, base_url: str) -> dict[str, Any]:
    base, valid_slug = normalize_base_url(base_url), validate_slug(slug)
    p = _SeriesPageParser(valid_slug)
    p.feed(html_text or "")
    p.close()

    title = p.title or p._first_h1 or valid_slug
    alt_titles, seen_alt = [], set()
    for raw in p.alt_titles_raw:
        for item in _split_alt_titles(raw, title):
            if (low := item.lower()) not in seen_alt:
                seen_alt.add(low)
                alt_titles.append(item)

    seasons = sorted(p.seasons)
    has_movies = p.has_staffel_0 or p.has_filme_path
    movies_key = "0" if p.has_staffel_0 else ("filme" if p.has_filme_path else None)

    if p.years_from_meta:
        y0, y1 = p.years_from_meta[0], p.years_from_meta[-1]
        years = f"{y0} – {y1}" if y0 != y1 else y0
    elif p.start_date and p.end_date and p.start_date != p.end_date:
        years = f"{p.start_date} – {p.end_date}"
    else:
        years = p.start_date or p.end_date

    rating = None
    if p.rating_label:
        m = re.search(r"(\d+\s*%)\s*von\s*([\d.]+)\s*Bewertungen", p.rating_label, re.IGNORECASE)
        if m:
            rating = {
                "percent": m.group(1),
                "count": m.group(2),
                "label": f"{m.group(1)} ({m.group(2)} ratings)",
            }
        else:
            rating = {"label": p.rating_label}
    elif p.rating_value is not None:
        rating = {"value": p.rating_value, "count": p.rating_count}

    initial_key = p.active_season
    if initial_key is None and p.canonical_href:
        m = re.search(rf"/anime/(?:stream/)?{re.escape(valid_slug)}/(staffel-(\d+)|filme)/?$", urlparse(p.canonical_href).path)
        if m:
            initial_key = "filme" if m.group(1) == "filme" else m.group(2)
    if initial_key is None:
        initial_key = "1" if 1 in seasons else (str(seasons[0]) if seasons else movies_key)

    initial_season = None
    if initial_key is not None:
        parsed_ep = parse_episodes_html(html_text, valid_slug, initial_key, base)
        if parsed_ep["episode_count"] > 0 or seasons or has_movies:
            initial_season = parsed_ep

    prefix = "/anime/stream/" if (p.saw_legacy_links and not p.saw_modern_links) else "/anime/"
    return {
        "slug": valid_slug, "title": title, "alternative_titles": alt_titles,
        "description": p.description, "cover_path": _normalize_cover_path(p.cover_raw, base),
        "years": years, "genres": p.genres, "rating": rating,
        "url": f"{base}{prefix}{valid_slug}", "seasons": seasons,
        "has_movies": has_movies, "movies_season_key": movies_key,
        "initial_season_key": initial_key, "initial_season": initial_season,
    }


def _filter_catalog(catalog: list[dict[str, Any]], query: str, limit: int = 40) -> list[dict[str, Any]]:
    q = query.strip().lower()
    if not q:
        return []
    scored = []
    for item in catalog:
        title_l = item.get("title", "").lower()
        slug_l = item.get("slug", "").lower()
        alts_l = [a.lower() for a in item.get("alternative_titles", [])]
        if title_l == q or q in alts_l:
            rank = 0
        elif title_l.startswith(q) or any(a.startswith(q) for a in alts_l):
            rank = 1
        elif q in title_l or any(q in a for a in alts_l):
            rank = 2
        elif q in slug_l:
            rank = 3
        else:
            continue
        scored.append((rank, title_l, item))
    scored.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in scored[:limit]]


_NOISE_TITLE_RE = re.compile(
    r"^(?:\d+|dub|sub|neu|(?:staffel|season|folge|episode|ep\.?|film|movie|ova|s\d+\s*e\d+)\b[\s\d·•:/-]*)$",
    re.IGNORECASE,
)
_TRAILING_EP_RE = re.compile(
    r"\s*(?:[-–—|·•]\s*)?(?:staffel|season|folge|episode)\s+\d+.*$|\s+s\d+\s*e\d+.*$|\s+(?:stream|online\s+schauen)$",
    re.IGNORECASE,
)
_NOISE_CLASS_TOKENS = (
    "lang-chip",
    "badge",
    "episode",
    "season",
    "count",
    "meta",
    "tag",
    "label",
    "rating",
    "year",
)


def _clean_browse_title(raw: str) -> str:
    text = strip_html(raw)
    if not text or _NOISE_TITLE_RE.fullmatch(text):
        return ""
    cleaned = _TRAILING_EP_RE.sub("", text).strip(" -–—|·•:")
    if not cleaned or _NOISE_TITLE_RE.fullmatch(cleaned):
        return ""
    return cleaned


class _BrowseCardsParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cards: list[dict[str, Any]] = []
        self._stack: list[dict[str, Any]] = []

    def _active_card(self) -> dict[str, Any] | None:
        for frame in reversed(self._stack):
            if frame.get("card") is not None:
                return frame["card"]
        return None

    def _new_card(self) -> dict[str, Any]:
        return {
            "slug": None,
            "is_legacy": False,
            "is_episode_link": False,
            "title": "",
            "link_title": "",
            "img_alt": "",
            "cover_raw": "",
            "year": "",
            "alt_raw": "",
            "modern_chips": [],
            "legacy_imgs": [],
        }

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        cls = _classes(ad)
        cls_str = ad.get("class", "").lower()

        card: dict[str, Any] | None = None
        if t == "a":
            href = ad.get("href", "")
            slug, is_legacy = _extract_anime_slug(href)
            is_ep_link = bool(re.search(r"/(?:staffel-\d+|episode-\d+|film-\d+)", href, re.IGNORECASE))
            parent_card = self._active_card()
            if slug:
                if parent_card is not None and (parent_card["slug"] is None or parent_card["slug"] == slug):
                    parent_card["slug"] = slug
                    parent_card["is_legacy"] = is_legacy
                    parent_card["is_episode_link"] = parent_card["is_episode_link"] or is_ep_link
                    if not parent_card["link_title"] and ad.get("title"):
                        parent_card["link_title"] = ad["title"]
                    if not parent_card["alt_raw"]:
                        parent_card["alt_raw"] = ad.get("data-alternative-title") or ad.get("data-alternativetitles") or ""
                else:
                    card = self._new_card()
                    card["slug"] = slug
                    card["is_legacy"] = is_legacy
                    card["is_episode_link"] = is_ep_link
                    card["link_title"] = ad.get("title", "")
                    card["alt_raw"] = ad.get("data-alternative-title") or ad.get("data-alternativetitles") or ""
        elif t in {"article", "li", "div"} and any(
            token in cls_str for token in ("coverlistitem", "series-card", "show-card", "anime-card", "seriescoverbox")
        ):
            if self._active_card() is None:
                card = self._new_card()

        ignore_text = t in {"svg", "small"} or any(tok in cls_str for tok in _NOISE_CLASS_TOKENS)
        frame: dict[str, Any] = {
            "tag": t,
            "card": card,
            "ignore_text": ignore_text,
            "in_heading": t in {"h2", "h3", "h4"} or ("title" in cls_str and t in {"span", "div", "p"} and not ignore_text),
            "in_chip": t == "span" and "lang-chip" in cls,
            "chip_mode": "dub" if "lang-chip--dub" in cls else ("sub" if "lang-chip--sub" in cls else ""),
            "chip_title": "",
            "chip_flag": "",
            "chip_txt": [],
            "in_chip_txt": "lang-chip__txt" in cls,
            "text": [],
        }

        cur = card or self._active_card()
        if cur is not None:
            for key in ("data-alternative-title", "data-alternativetitles"):
                if ad.get(key) and not cur["alt_raw"]:
                    cur["alt_raw"] = ad[key]
            if t == "img":
                src = ad.get("data-src") or ad.get("data-original") or ad.get("src") or ""
                src_l = src.lower()
                if "flag" in cls or src_l.endswith(".svg") or ".svg?" in src_l:
                    cur["legacy_imgs"].append(ad)
                elif src and not src.startswith("data:") and not cur["cover_raw"]:
                    cur["cover_raw"] = src
                    if ad.get("alt") and not cur["img_alt"]:
                        cur["img_alt"] = ad["alt"]
            for f in reversed(self._stack):
                if f.get("in_chip"):
                    if t == "svg" and ad.get("title"):
                        f["chip_title"] = ad["title"]
                    elif t == "use" and (ad.get("href") or ad.get("xlink:href")):
                        f["chip_flag"] = ad.get("href") or ad.get("xlink:href") or ""
                    break

        if t not in {"img", "br", "hr", "meta", "link", "input", "use"}:
            self._stack.append(frame)

    def handle_data(self, data: str) -> None:
        in_noise = False
        for frame in reversed(self._stack):
            if frame.get("in_chip_txt"):
                for cf in reversed(self._stack):
                    if cf.get("in_chip"):
                        cf["chip_txt"].append(data)
                        break
            if frame.get("ignore_text"):
                in_noise = True
            if not in_noise:
                if frame.get("in_heading"):
                    frame["text"].append(data)
                if frame.get("tag") == "a" and frame.get("card") is not None:
                    frame["text"].append(data)
            if frame.get("card") is not None:
                in_noise = False

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx]["tag"] == t:
                popped = self._stack[idx:]
                del self._stack[idx:]
                for frame in reversed(popped):
                    if frame.get("in_chip"):
                        cur = self._active_card()
                        if cur is not None:
                            cur["modern_chips"].append(
                                {
                                    "flag_id": frame["chip_flag"],
                                    "title": frame["chip_title"],
                                    "mode": frame["chip_mode"] or "".join(frame["chip_txt"]),
                                }
                            )
                    if frame.get("in_heading"):
                        txt = _clean(frame["text"])
                        cur = frame.get("card") or self._active_card()
                        if cur is not None and txt and not cur["title"]:
                            cur["title"] = txt
                    card = frame.get("card")
                    if card is not None and card["slug"]:
                        if not card["title"] and frame.get("tag") == "a":
                            txt = _clean(frame["text"])
                            if txt and len(txt) < 120:
                                card["title"] = txt
                        self.cards.append(card)
                break


def parse_browse_html(html_text: str, base_url: str) -> list[dict[str, Any]]:
    base = normalize_base_url(base_url)
    parser = _BrowseCardsParser()
    parser.feed(html_text or "")
    parser.close()

    by_slug: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    for card in parser.cards:
        slug = card["slug"]
        if not slug:
            continue
        cover_path = _normalize_cover_path(card["cover_raw"], base)
        if card["is_episode_link"] and cover_path is None:
            continue

        heading_clean = _clean_browse_title(card["title"])
        img_alt_clean = _clean_browse_title(card["img_alt"])
        link_title_clean = _clean_browse_title(card["link_title"])
        if img_alt_clean and (
            not heading_clean
            or (img_alt_clean.lower() in heading_clean.lower() and heading_clean.lower() != img_alt_clean.lower())
        ):
            title = img_alt_clean
        else:
            title = heading_clean or img_alt_clean or link_title_clean or slug
        langs: dict[str, dict[str, Any]] = {}
        for chip in card["modern_chips"]:
            lang = normalize_lang_chip(chip["flag_id"], chip["title"], chip["mode"])
            if lang and lang["code"] not in langs:
                langs[lang["code"]] = lang
        for img in card["legacy_imgs"]:
            lang = normalize_language(
                img.get("src") or img.get("data-src") or "",
                img.get("title") or "",
                img.get("alt") or "",
            )
            if lang and lang["code"] not in langs:
                langs[lang["code"]] = lang
        alt_titles = _split_alt_titles(card["alt_raw"], title)

        if slug not in by_slug:
            order.append(slug)
            by_slug[slug] = _summary(
                base,
                slug,
                title,
                card["is_legacy"],
                alt_titles=alt_titles,
                year=card["year"],
                cover_path=cover_path,
                languages=_sort_languages(list(langs.values())),
            )
        else:
            existing = by_slug[slug]
            if not existing.get("cover_path") and cover_path:
                existing["cover_path"] = cover_path
            if (existing.get("title") == slug or not existing.get("title")) and title != slug:
                existing["title"] = title
            if langs:
                merged = {l["code"]: l for l in existing.get("languages", [])}
                merged.update(langs)
                existing["languages"] = _sort_languages(list(merged.values()))
            if alt_titles and not existing.get("alternative_titles"):
                existing["alternative_titles"] = alt_titles

    return [by_slug[s] for s in order]


class AniworldClient:
    CATALOG_TTL, BROWSE_TTL, SEARCH_TTL, SERIES_TTL, SEASON_TTL, COVER_TTL = 1800.0, 600.0, 300.0, 600.0, 600.0, 3600.0

    def __init__(self, default_base_url: str = DEFAULT_BASE_URL, session: requests.Session | None = None, timeout: tuple[int, int] = DEFAULT_TIMEOUT) -> None:
        self.default_base_url = normalize_base_url(default_base_url)
        self.timeout = timeout
        self._cache = TTLCache()
        self._session = session or requests.Session()
        if session is None:
            self._session.headers.update({
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
            })

    def clear_cache(self) -> None:
        self._cache.clear()

    def _resolve_base(self, base_url: str | None) -> str:
        return self.default_base_url if not (base_url and base_url.strip()) else normalize_base_url(base_url)

    def _request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        try:
            response = self._session.request(method, url, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            raise AniworldNetworkError(
                f"Connection to {urlparse(url).netloc} failed: {exc}",
                code="errors.aniworld.network",
                params={"host": urlparse(url).netloc, "detail": str(exc)},
            ) from exc
        body = response.text if isinstance(response.text, str) else ""
        if detect_challenge(response.status_code, body):
            raise AniworldBlockedError(
                "Bot or CAPTCHA protection detected (e.g. Cloudflare). This tool does not bypass protections.",
                code="errors.aniworld.blocked",
            )
        if response.status_code == 404:
            raise AniworldNotFoundError(
                "The requested entry was not found on AniWorld (404).",
                code="errors.aniworld.not_found",
            )
        if response.status_code >= 400:
            raise AniworldNetworkError(
                f"AniWorld responded with HTTP status {response.status_code}.",
                code="errors.aniworld.http_status",
                params={"status": response.status_code},
            )
        return response

    def _fetch_first(
        self,
        urls: list[str],
        referer: str,
        not_found_msg: str,
        *,
        not_found_code: str = "errors.aniworld.not_found",
    ) -> requests.Response:
        for url in urls:
            try:
                return self._request("GET", url, headers={"Referer": referer})
            except AniworldNotFoundError:
                continue
        raise AniworldNotFoundError(not_found_msg, code=not_found_code)

    def get_catalog(self, base_url: str | None = None, refresh: bool = False) -> list[dict[str, Any]]:
        base = self._resolve_base(base_url)
        key = ("catalog", base)
        if not refresh and (cached := self._cache.get(key)) is not None:
            return cached
        entries = parse_catalog_html(self._request("GET", f"{base}/animes", headers={"Referer": f"{base}/"}).text, base)
        self._cache.set(key, entries, self.CATALOG_TTL)
        return entries

    def get_browse(
        self,
        category: str = "popular",
        base_url: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        cat = (category or "popular").strip().lower()
        if cat not in {"popular", "new", "all"}:
            raise AppValueError(
                "errors.validation.invalid_category",
                "Invalid category (expected: popular, new, or all).",
            )
        base = self._resolve_base(base_url)
        key = ("browse", base, cat)
        if not refresh and (cached := self._cache.get(key)) is not None:
            return cached

        items: list[dict[str, Any]] = []
        source = cat
        if cat == "all":
            items = [
                {**entry, "cover_path": entry.get("cover_path"), "languages": entry.get("languages", [])}
                for entry in self.get_catalog(base_url=base, refresh=refresh)
            ]
            source = "catalog"
        else:
            candidates = (
                [f"{base}/beliebte-animes", f"{base}/"]
                if cat == "popular"
                else [f"{base}/", f"{base}/neu", f"{base}/beliebte-animes"]
            )
            last_error: AniworldError | None = None
            for url in candidates:
                try:
                    resp = self._request("GET", url, headers={"Referer": f"{base}/"})
                    parsed = parse_browse_html(resp.text, base)
                    if parsed:
                        items = parsed
                        source = url.removeprefix(base) or "/"
                        last_error = None
                        break
                except AniworldBlockedError:
                    raise
                except AniworldError as exc:
                    last_error = exc
            if not items:
                try:
                    items = [
                        {**entry, "cover_path": entry.get("cover_path"), "languages": entry.get("languages", [])}
                        for entry in self.get_catalog(base_url=base, refresh=refresh)
                    ]
                    source = "catalog_fallback"
                except AniworldBlockedError:
                    raise
                except AniworldError:
                    raise last_error or AniworldNetworkError(
                        "Failed to load catalog.",
                        code="errors.aniworld.catalog_failed",
                    )

        payload = {
            "category": cat,
            "base_url": base,
            "source": source,
            "count": len(items),
            "results": items,
        }
        self._cache.set(key, payload, self.BROWSE_TTL)
        return payload

    def search(self, query: str, base_url: str | None = None, refresh: bool = False) -> dict[str, Any]:
        cleaned = (query or "").strip()
        if not cleaned:
            raise AppValueError(
                "errors.validation.empty_query",
                "Please enter a search query.",
            )
        base = self._resolve_base(base_url)
        key = ("search", base, cleaned.lower())
        if not refresh and (cached := self._cache.get(key)) is not None:
            return cached

        results, source, last_error = [], "suggest", None
        try:
            resp = self._request("GET", f"{base}/api/search/suggest", params={"term": cleaned}, headers={"Referer": f"{base}/suche"})
            results = parse_suggest_json(resp.json(), base)
        except AniworldBlockedError:
            raise
        except (AniworldError, ValueError) as exc:
            last_error = exc if isinstance(exc, AniworldError) else None

        if not results and last_error is not None:
            try:
                resp = self._request("POST", f"{base}/ajax/search", headers={"X-Requested-With": "XMLHttpRequest", "Referer": f"{base}/search"}, data={"keyword": cleaned})
                text = resp.text or ""
                if text.lstrip().startswith(("[", "{")):
                    try:
                        results = parse_search_json(resp.json(), base)
                    except ValueError:
                        results = parse_search_html(text, base)
                else:
                    results = parse_search_html(text, base)
                source, last_error = "ajax", None
            except AniworldBlockedError:
                raise
            except AniworldError as exc:
                last_error = exc

        if not results:
            try:
                results = _filter_catalog(self.get_catalog(base_url=base, refresh=refresh), cleaned)
                source = "catalog_fallback"
            except AniworldBlockedError:
                raise
            except AniworldError:
                raise last_error or AniworldNetworkError(
                    "Search failed.",
                    code="errors.aniworld.search_failed",
                )

        payload = {"query": cleaned, "base_url": base, "source": source, "count": len(results), "results": results}
        self._cache.set(key, payload, self.SEARCH_TTL)
        return payload

    def get_series(self, slug: str, base_url: str | None = None, refresh: bool = False) -> dict[str, Any]:
        valid_slug, base = validate_slug(slug), self._resolve_base(base_url)
        key = ("series", base, valid_slug)
        if not refresh and (cached := self._cache.get(key)) is not None:
            return cached
        resp = self._fetch_first(
            [urljoin(f"{base}/", rel) for rel in (f"anime/{valid_slug}", f"anime/stream/{valid_slug}")],
            f"{base}/",
            "The requested entry was not found on AniWorld (404).",
            not_found_code="errors.aniworld.not_found",
        )
        series = parse_series_html(resp.text, valid_slug, base)
        self._cache.set(key, series, self.SERIES_TTL)
        if series.get("initial_season") and series.get("initial_season_key"):
            self._cache.set(("season", base, valid_slug, series["initial_season_key"]), series["initial_season"], self.SEASON_TTL)
        return series

    def get_season(self, slug: str, season_key: str, base_url: str | None = None, refresh: bool = False) -> dict[str, Any]:
        valid_slug, valid_season, base = validate_slug(slug), validate_season_key(season_key), self._resolve_base(base_url)
        key = ("season", base, valid_slug, valid_season)
        if not refresh and (cached := self._cache.get(key)) is not None:
            return cached
        candidates = {
            "0": [f"{base}/anime/{valid_slug}/staffel-0", f"{base}/anime/stream/{valid_slug}/filme"],
            "filme": [f"{base}/anime/{valid_slug}/staffel-0", f"{base}/anime/{valid_slug}/filme", f"{base}/anime/stream/{valid_slug}/filme"],
        }.get(valid_season, [f"{base}/anime/{valid_slug}/staffel-{valid_season}", f"{base}/anime/stream/{valid_slug}/staffel-{valid_season}"])
        resp = self._fetch_first(
            candidates,
            f"{base}/anime/{valid_slug}",
            "The requested season was not found on AniWorld (404).",
            not_found_code="errors.aniworld.season_not_found",
        )
        data = parse_episodes_html(resp.text, valid_slug, valid_season, base)
        self._cache.set(key, data, self.SEASON_TTL)
        return data

    def fetch_cover(self, path: str, base_url: str | None = None) -> tuple[bytes, str]:
        valid_path, base = validate_cover_path(path), self._resolve_base(base_url)
        key = ("cover", base, valid_path)
        if (cached := self._cache.get(key)) is not None:
            return cached
        resp = self._request("GET", f"{base}{valid_path}", headers={"Referer": f"{base}/"})
        ctype = resp.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if not ctype.startswith("image/"):
            raise AniworldNotFoundError(
                "Cover file is not a valid image.",
                code="errors.aniworld.invalid_cover",
            )
        result = (resp.content, ctype)
        self._cache.set(key, result, self.COVER_TTL)
        return result
