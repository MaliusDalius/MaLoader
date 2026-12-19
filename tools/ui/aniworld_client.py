"""Read-only client and HTML parser for AniWorld.to catalog data."""

from __future__ import annotations

import html
import re
import threading
import time
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

DEFAULT_BASE_URL = "https://aniworld.to"
DEFAULT_TIMEOUT: tuple[int, int] = (8, 15)

_SLUG_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_SEASON_NUM_RE = re.compile(r"^(0|[1-9]\d*)$")
_MEDIA_QUERY_RE = re.compile(r"^format=(jpg|jpeg|png|webp|avif)$")
_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")

_CANONICAL_LANG_ORDER: dict[str, int] = {
    "ger-dub": 0,
    "ger-sub": 1,
    "eng-sub": 2,
    "eng-dub": 3,
    "eng-ger-sub": 4,
    "jap-dub": 5,
}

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


class AniworldError(Exception):
    """Base error for AniWorld client operations."""


class AniworldBlockedError(AniworldError):
    """Raised when an anti-bot, Cloudflare, or CAPTCHA page blocks access."""


class AniworldNotFoundError(AniworldError):
    """Raised when the requested anime or season does not exist."""


class AniworldNetworkError(AniworldError):
    """Raised when network transport or upstream HTTP fails."""


def normalize_base_url(base_url: str | None) -> str:
    """Validate and normalize a base URL, defaulting to https://aniworld.to."""
    if base_url is None or not base_url.strip():
        return DEFAULT_BASE_URL

    candidate = base_url.strip()
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(
            "Ungültige Basis-URL. Erwartet wird eine http:// oder https:// URL."
        )
    if parsed.username or parsed.password:
        raise ValueError("Basis-URL darf keine Zugangsdaten enthalten.")

    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def validate_slug(slug: str) -> str:
    """Ensure an anime slug contains only safe path characters."""
    cleaned = (slug or "").strip()
    if not cleaned or not _SLUG_RE.fullmatch(cleaned) or cleaned in {".", "..", "stream"}:
        raise ValueError("Ungültiger Anime-Slug.")
    return cleaned


def validate_season_key(season_key: str) -> str:
    """Validate a season identifier ('filme', '0', or a positive integer string)."""
    cleaned = (season_key or "").strip().lower()
    if cleaned == "filme" or _SEASON_NUM_RE.fullmatch(cleaned):
        return cleaned
    raise ValueError("Ungültige Staffel-Angabe (erwartet Nummer oder 'filme').")


def validate_cover_path(path: str) -> str:
    """Validate a local cover asset path under /media/images/ or /public/."""
    cleaned = (path or "").strip()
    if (
        not cleaned
        or ".." in cleaned
        or "\\" in cleaned
        or "@" in cleaned
        or "//" in cleaned
        or any(ch.isspace() for ch in cleaned)
    ):
        raise ValueError("Ungültiger Cover-Pfad.")

    parsed = urlparse(cleaned)
    if parsed.scheme or parsed.netloc:
        raise ValueError("Cover-Pfad muss relativ sein.")

    rel_path = parsed.path
    if rel_path.startswith("/media/images/"):
        if parsed.query and not _MEDIA_QUERY_RE.fullmatch(parsed.query):
            raise ValueError("Ungültiger Cover-Query-Parameter.")
        return f"{rel_path}?{parsed.query}" if parsed.query else rel_path

    if rel_path.startswith("/public/"):
        if parsed.query:
            raise ValueError("Ungültiger Cover-Query-Parameter.")
        return rel_path

    raise ValueError("Cover-Pfad muss mit /media/images/ oder /public/ beginnen.")


class TTLCache:
    """Thread-safe in-memory key-value cache with per-entry TTL."""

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
        expires_at = time.monotonic() + max(0.0, ttl_seconds)
        with self._lock:
            self._data[key] = (expires_at, value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


def detect_challenge(status_code: int, body: str) -> bool:
    """Return True if the HTTP response appears to be an anti-bot/CAPTCHA gate."""
    lower = (body or "").lower()
    if any(marker in lower for marker in _CHALLENGE_MARKERS):
        return True
    if status_code in {403, 503, 429} and ("cloudflare" in lower or "captcha" in lower):
        return True
    return False


def strip_html(text: str) -> str:
    """Remove HTML tags, unescape entities, and collapse whitespace."""
    if not text:
        return ""
    without_tags = _TAG_RE.sub(" ", text)
    unescaped = html.unescape(without_tags)
    return _WHITESPACE_RE.sub(" ", unescaped).strip()


def _split_alt_titles(raw: str, main_title: str = "") -> list[str]:
    if not raw:
        return []
    parts = re.split(r"\s*[,;|]\s*", strip_html(raw))
    seen: set[str] = set()
    main_lower = main_title.strip().lower()
    result: list[str] = []
    for part in parts:
        cleaned = part.strip()
        lowered = cleaned.lower()
        if not cleaned or lowered == main_lower or lowered in seen:
            continue
        seen.add(lowered)
        result.append(cleaned)
    return result


def normalize_lang_chip(
    flag_id: str = "",
    title: str = "",
    mode: str = "",
) -> dict[str, Any] | None:
    """Normalize a 2026 AniWorld .lang-chip (flag icon + DUB/SUB mode) into a descriptor."""
    flag_clean = (flag_id or "").strip().lower().lstrip("#")
    if flag_clean.startswith("icon-flag-"):
        flag_clean = flag_clean[len("icon-flag-") :]

    title_clean = strip_html(title)
    title_l = title_clean.lower()
    mode_l = strip_html(mode).lower()

    is_dub = "dub" in mode_l
    is_sub = "sub" in mode_l

    if not flag_clean:
        if "deutsch" in title_l or "german" in title_l:
            flag_clean = "german"
        elif "englisch" in title_l or "english" in title_l:
            flag_clean = "english"
        elif "japanisch" in title_l or "japanese" in title_l:
            flag_clean = "japanese"

    if flag_clean == "german" and is_dub:
        return {
            "code": "ger-dub",
            "label": "GerDub",
            "audio": "Deutsch",
            "sub": None,
            "category": "dub",
        }
    if flag_clean == "german" and is_sub:
        return {
            "code": "ger-sub",
            "label": "GerSub",
            "audio": "Japanisch",
            "sub": "Deutsch",
            "category": "sub",
        }
    if flag_clean == "english" and is_sub:
        return {
            "code": "eng-sub",
            "label": "EngSub",
            "audio": "Japanisch",
            "sub": "Englisch",
            "category": "sub",
        }
    if flag_clean == "english" and is_dub:
        return {
            "code": "eng-dub",
            "label": "EngDub",
            "audio": "Englisch",
            "sub": None,
            "category": "dub",
        }
    if flag_clean == "japanese" and is_dub:
        return {
            "code": "jap-dub",
            "label": "JapDub",
            "audio": "Japanisch",
            "sub": None,
            "category": "dub",
        }

    base_name = title_clean or flag_clean
    if not base_name:
        return None
    suffix = "Dub" if is_dub else ("Sub" if is_sub else "")
    label = f"{base_name}{suffix}" if suffix and suffix.lower() not in base_name.lower() else base_name
    code = re.sub(r"[^a-z0-9]+", "-", f"{flag_clean or base_name}-{mode_l}".lower()).strip("-") or "unknown"
    return {
        "code": code,
        "label": label,
        "audio": "Japanisch" if is_sub else base_name,
        "sub": base_name if is_sub else None,
        "category": "sub" if is_sub else "dub",
    }


def normalize_language(
    src: str = "",
    title: str = "",
    alt: str = "",
    lang_key: str = "",
) -> dict[str, Any] | None:
    """Normalize a legacy AniWorld flag image or data-lang-key into a structured descriptor."""
    src_l = (src or "").strip().lower()
    title_c = strip_html(title)
    alt_c = strip_html(alt)
    title_l = title_c.lower()
    alt_l = alt_c.lower()
    combined = f"{title_l} {alt_l}".strip()
    key_c = (lang_key or "").strip()

    filename = src_l.rsplit("/", 1)[-1].split("?", 1)[0] if src_l else ""

    if filename == "english-german.svg":
        return {
            "code": "eng-ger-sub",
            "label": "Eng/GerSub",
            "audio": "Englisch",
            "sub": "Deutsch",
            "category": "sub",
        }

    if filename == "japanese-german.svg":
        return {
            "code": "ger-sub",
            "label": "GerSub",
            "audio": "Japanisch",
            "sub": "Deutsch",
            "category": "sub",
        }

    if filename == "japanese-english.svg":
        return {
            "code": "eng-sub",
            "label": "EngSub",
            "audio": "Japanisch",
            "sub": "Englisch",
            "category": "sub",
        }

    if filename == "german.svg":
        return {
            "code": "ger-dub",
            "label": "GerDub",
            "audio": "Deutsch",
            "sub": None,
            "category": "dub",
        }

    if filename == "english.svg":
        return {
            "code": "eng-dub",
            "label": "EngDub",
            "audio": "Englisch",
            "sub": None,
            "category": "dub",
        }

    if (
        key_c == "3"
        or "deutsche untertitel" in combined
        or "gersub" in combined
        or "jap/ger" in combined
    ):
        return {
            "code": "ger-sub",
            "label": "GerSub",
            "audio": "Japanisch",
            "sub": "Deutsch",
            "category": "sub",
        }

    if (
        key_c == "2"
        or "englische untertitel" in combined
        or "engsub" in combined
        or "jap/eng" in combined
    ):
        return {
            "code": "eng-sub",
            "label": "EngSub",
            "audio": "Japanisch",
            "sub": "Englisch",
            "category": "sub",
        }

    if key_c == "1" or (
        ("deutsch" in combined or "gerdub" in combined)
        and "untertitel" not in combined
        and "sub" not in combined
    ):
        return {
            "code": "ger-dub",
            "label": "GerDub",
            "audio": "Deutsch",
            "sub": None,
            "category": "dub",
        }

    if key_c == "4" or (
        ("englisch" in combined or "english" in combined or "engdub" in combined)
        and "untertitel" not in combined
        and "sub" not in combined
    ):
        return {
            "code": "eng-dub",
            "label": "EngDub",
            "audio": "Englisch",
            "sub": None,
            "category": "dub",
        }

    stem = filename.removesuffix(".svg") if filename.endswith(".svg") else ""
    fallback_label = title_c or alt_c or stem
    if not fallback_label:
        return None

    code_slug = re.sub(r"[^a-z0-9]+", "-", (stem or fallback_label).lower()).strip("-")
    if not code_slug:
        code_slug = "unknown"
    is_sub = "untertitel" in combined or "sub" in combined or "-" in stem
    return {
        "code": code_slug,
        "label": fallback_label,
        "audio": fallback_label,
        "sub": fallback_label if is_sub else None,
        "category": "sub" if is_sub else "dub",
    }


def _sort_languages(langs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        langs,
        key=lambda item: (
            _CANONICAL_LANG_ORDER.get(item["code"], 999),
            item["label"].lower(),
        ),
    )


def _extract_anime_slug(href: str) -> tuple[str | None, bool]:
    """Return (slug, is_legacy_stream_path) from an /anime/... or /anime/stream/... URL."""
    if not href:
        return None, False
    path = urlparse(href.strip()).path

    legacy_m = re.search(r"/anime/stream/([a-zA-Z0-9._-]+)(?:/|$)", path)
    if legacy_m:
        slug = legacy_m.group(1)
        if _SLUG_RE.fullmatch(slug) and slug not in {".", ".."}:
            return slug, True

    modern_m = re.search(r"/anime/([a-zA-Z0-9._-]+)(?:/|$)", path)
    if modern_m:
        slug = modern_m.group(1)
        if _SLUG_RE.fullmatch(slug) and slug not in {".", "..", "stream"}:
            return slug, False

    return None, False


class _AnchorParser(HTMLParser):
    """Lightweight parser extracting <a> elements with attributes and inner text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            attr_dict = {k.lower(): (v or "") for k, v in attrs}
            self._current = attr_dict
            self._text_parts = []

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._current is not None:
            text = _WHITESPACE_RE.sub(" ", "".join(self._text_parts)).strip()
            self._current["text"] = text
            self.anchors.append(self._current)
            self._current = None
            self._text_parts = []


def parse_suggest_json(payload: Any, base_url: str) -> list[dict[str, Any]]:
    """Parse JSON returned by /api/search/suggest?term=... into anime summaries."""
    if not isinstance(payload, dict):
        return []
    shows = payload.get("shows")
    if not isinstance(shows, list):
        return []

    base = normalize_base_url(base_url)
    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    for entry in shows:
        if not isinstance(entry, dict):
            continue
        link = str(entry.get("url") or entry.get("link") or "")
        slug, is_legacy = _extract_anime_slug(link)
        if not slug or slug in seen:
            continue
        seen.add(slug)

        title = strip_html(str(entry.get("name") or entry.get("title") or "")) or slug
        raw_year = entry.get("year")
        year = str(raw_year).strip() if raw_year not in (None, "", 0) else ""
        poster = str(entry.get("poster") or "").strip()
        cover_path = None
        if poster and _SLUG_RE.fullmatch(poster):
            try:
                cover_path = validate_cover_path(f"/media/images/channel/desktop/{poster}?format=jpg")
            except ValueError:
                cover_path = None

        path_prefix = "/anime/stream/" if is_legacy else "/anime/"
        results.append(
            {
                "slug": slug,
                "title": title,
                "alternative_titles": [],
                "description": f"Erscheinungsjahr: {year}" if year else "",
                "year": year,
                "cover_path": cover_path,
                "url": f"{base}{path_prefix}{slug}",
            }
        )

    return results


def parse_search_json(payload: Any, base_url: str) -> list[dict[str, Any]]:
    """Parse JSON returned by legacy /ajax/search into deduplicated anime summaries."""
    if isinstance(payload, dict) and "shows" in payload:
        return parse_suggest_json(payload, base_url)
    if not isinstance(payload, list):
        return []

    base = normalize_base_url(base_url)
    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    for entry in payload:
        if not isinstance(entry, dict):
            continue
        link = str(entry.get("link") or entry.get("url") or "")
        slug, is_legacy = _extract_anime_slug(link)
        if not slug or slug in seen:
            continue
        seen.add(slug)

        title = strip_html(str(entry.get("title") or entry.get("name") or "")) or slug
        description = strip_html(str(entry.get("description") or ""))
        alt_titles = _split_alt_titles(
            str(entry.get("alternativeTitle") or entry.get("alternative_title") or ""),
            title,
        )
        path_prefix = "/anime/stream/" if is_legacy else "/anime/"
        results.append(
            {
                "slug": slug,
                "title": title,
                "alternative_titles": alt_titles,
                "description": description,
                "url": f"{base}{path_prefix}{slug}",
            }
        )

    return results


def parse_search_html(html_text: str, base_url: str) -> list[dict[str, Any]]:
    """Fallback HTML parser when a search endpoint responds with HTML markup."""
    base = normalize_base_url(base_url)
    parser = _AnchorParser()
    parser.feed(html_text or "")
    parser.close()

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for anchor in parser.anchors:
        slug, is_legacy = _extract_anime_slug(anchor.get("href", ""))
        if not slug or slug in seen:
            continue
        seen.add(slug)
        title = anchor.get("text") or strip_html(anchor.get("title", "")) or slug
        alt_raw = anchor.get("data-alternative-title") or anchor.get("data-alternativetitles") or ""
        alt_titles = _split_alt_titles(alt_raw, title)
        path_prefix = "/anime/stream/" if is_legacy else "/anime/"
        results.append(
            {
                "slug": slug,
                "title": title,
                "alternative_titles": alt_titles,
                "description": "",
                "url": f"{base}{path_prefix}{slug}",
            }
        )
    return results


def parse_catalog_html(html_text: str, base_url: str) -> list[dict[str, Any]]:
    """Parse the /animes A-Z catalog page into unique anime entries."""
    base = normalize_base_url(base_url)
    parser = _AnchorParser()
    parser.feed(html_text or "")
    parser.close()

    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    modern_link_re = re.compile(r"^/anime/([a-zA-Z0-9._-]+)/?$")
    legacy_link_re = re.compile(r"^/anime/stream/([a-zA-Z0-9._-]+)/?$")

    for anchor in parser.anchors:
        href = anchor.get("href", "").strip()
        path = urlparse(href).path

        is_legacy = False
        match = legacy_link_re.match(path)
        if match:
            slug = match.group(1)
            is_legacy = True
        else:
            match = modern_link_re.match(path)
            if not match:
                continue
            slug = match.group(1)
            if slug == "stream":
                continue

        if slug in seen or slug in {".", ".."}:
            continue
        seen.add(slug)

        title = anchor.get("text") or strip_html(anchor.get("title", "")) or slug
        alt_raw = anchor.get("data-alternative-title") or anchor.get("data-alternativetitles") or ""
        alt_titles = _split_alt_titles(alt_raw, title)
        path_prefix = "/anime/stream/" if is_legacy else "/anime/"
        entries.append(
            {
                "slug": slug,
                "title": title,
                "alternative_titles": alt_titles,
                "description": "",
                "url": f"{base}{path_prefix}{slug}",
            }
        )

    return entries


class _EpisodesTableParser(HTMLParser):
    """Extract episode rows from modern .episode-table or legacy .seasonEpisodesList."""

    def __init__(self, slug: str, season_key: str) -> None:
        super().__init__(convert_charrefs=True)
        self.slug = slug
        self.season_key = season_key
        self.rows: list[dict[str, Any]] = []

        self._table_depth = 0
        self._table_mode = ""  # "modern" | "legacy"
        self._in_row = False
        self._row_has_marker = False
        self._row_onclick = ""
        self._row_links: list[str] = []
        self._row_ep_num_meta = ""

        # Number cell
        self._in_num_cell = False
        self._num_cell_parts: list[str] = []
        self._td_count = 0
        self._in_first_cell = False
        self._first_cell_parts: list[str] = []

        # Title cell
        self._in_title_cell = False
        self._title_cell_depth = 0
        self._in_strong = False
        self._in_span = False
        self._strong_parts: list[str] = []
        self._span_parts: list[str] = []
        self._title_cell_parts: list[str] = []

        # Legacy language extraction
        self._in_edit_cell = False
        self._edit_cell_depth = 0
        self._legacy_imgs: list[dict[str, str]] = []
        self._row_lang_keys: list[str] = []

        # Modern language extraction (.episode-language-cell -> .lang-chip)
        self._in_lang_cell = False
        self._lang_cell_depth = 0
        self._in_lang_chip = False
        self._lang_chip_depth = 0
        self._chip_mode = ""
        self._chip_title = ""
        self._chip_flag_id = ""
        self._chip_in_txt = False
        self._chip_txt_parts: list[str] = []
        self._modern_chips: list[dict[str, str]] = []

    @staticmethod
    def _classes(attrs: dict[str, str]) -> set[str]:
        return set(attrs.get("class", "").split())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_dict = {k.lower(): (v or "") for k, v in attrs}
        classes = self._classes(attr_dict)

        if tag_l == "table":
            if self._table_depth > 0:
                self._table_depth += 1
            elif "episode-table" in classes:
                self._table_depth = 1
                self._table_mode = "modern"
            elif "seasonEpisodesList" in classes or "seasonepisodeslist" in attr_dict.get("class", "").lower():
                self._table_depth = 1
                self._table_mode = "legacy"
            return

        if self._table_depth == 0:
            return

        if tag_l == "tr":
            self._in_row = True
            self._row_has_marker = bool(
                attr_dict.get("data-episode-season-id")
                or "episode-row" in classes
            )
            self._row_onclick = attr_dict.get("onclick", "")
            self._row_links = []
            self._row_ep_num_meta = ""
            self._td_count = 0
            self._in_num_cell = False
            self._num_cell_parts = []
            self._in_first_cell = False
            self._first_cell_parts = []
            self._in_title_cell = False
            self._title_cell_depth = 0
            self._strong_parts = []
            self._span_parts = []
            self._title_cell_parts = []
            self._in_edit_cell = False
            self._edit_cell_depth = 0
            self._legacy_imgs = []
            self._row_lang_keys = []
            self._in_lang_cell = False
            self._lang_cell_depth = 0
            self._in_lang_chip = False
            self._lang_chip_depth = 0
            self._modern_chips = []
            return

        if not self._in_row:
            return

        if attr_dict.get("data-lang-key"):
            self._row_lang_keys.append(attr_dict["data-lang-key"])

        if tag_l in {"th", "td"}:
            self._td_count += 1
            if self._td_count == 1:
                self._in_first_cell = True

            if "episode-number-cell" in classes:
                self._in_num_cell = True

            if "episode-title-cell" in classes or "seasonEpisodeTitle" in classes or "seasonepisodetitle" in attr_dict.get("class", "").lower():
                self._in_title_cell = True
                self._title_cell_depth = 1
            elif self._in_title_cell:
                self._title_cell_depth += 1

            if "episode-language-cell" in classes:
                self._in_lang_cell = True
                self._lang_cell_depth = 1
            elif self._in_lang_cell:
                self._lang_cell_depth += 1

            if "editFunctions" in classes or "editfunctions" in attr_dict.get("class", "").lower():
                self._in_edit_cell = True
                self._edit_cell_depth = 1
            elif self._in_edit_cell:
                self._edit_cell_depth += 1
            return

        if self._in_title_cell:
            if tag_l in {"div", "p"}:
                self._title_cell_depth += 1
            elif tag_l in {"strong", "b"}:
                self._in_strong = True
            elif tag_l == "span":
                self._in_span = True

        if self._in_lang_cell:
            if tag_l == "span" and "lang-chip" in classes:
                self._in_lang_chip = True
                self._lang_chip_depth = 1
                self._chip_mode = (
                    "dub"
                    if "lang-chip--dub" in classes
                    else ("sub" if "lang-chip--sub" in classes else "")
                )
                self._chip_title = ""
                self._chip_flag_id = ""
                self._chip_in_txt = False
                self._chip_txt_parts = []
                return
            if self._in_lang_chip:
                if tag_l == "span":
                    self._lang_chip_depth += 1
                    if "lang-chip__txt" in classes:
                        self._chip_in_txt = True
                elif tag_l == "svg" and attr_dict.get("title"):
                    self._chip_title = attr_dict["title"]
                elif tag_l == "use":
                    href = attr_dict.get("href") or attr_dict.get("xlink:href") or ""
                    if href:
                        self._chip_flag_id = href
            return

        if self._in_edit_cell and tag_l in {"div", "p", "a"}:
            self._edit_cell_depth += 1

        if tag_l == "meta" and attr_dict.get("itemprop") == "episodeNumber":
            self._row_ep_num_meta = attr_dict.get("content", "")
            return

        if tag_l == "a" and attr_dict.get("href"):
            self._row_links.append(attr_dict["href"])

        if tag_l == "img" and self._table_mode == "legacy":
            if self._in_edit_cell or "flag" in classes or ".svg" in (attr_dict.get("src") or attr_dict.get("data-src") or "").lower():
                self._legacy_imgs.append(attr_dict)

    def handle_data(self, data: str) -> None:
        if not self._in_row:
            return
        if self._in_first_cell:
            self._first_cell_parts.append(data)
        if self._in_num_cell:
            self._num_cell_parts.append(data)
        if self._in_title_cell:
            self._title_cell_parts.append(data)
            if self._in_strong:
                self._strong_parts.append(data)
            if self._in_span:
                self._span_parts.append(data)
        if self._in_lang_chip and self._chip_in_txt:
            self._chip_txt_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if self._table_depth == 0:
            return

        if tag_l == "table":
            self._table_depth -= 1
            return

        if not self._in_row:
            return

        if self._in_lang_chip:
            if tag_l == "span":
                if self._chip_in_txt:
                    self._chip_in_txt = False
                self._lang_chip_depth -= 1
                if self._lang_chip_depth <= 0:
                    self._modern_chips.append(
                        {
                            "flag_id": self._chip_flag_id,
                            "title": self._chip_title,
                            "mode": self._chip_mode or "".join(self._chip_txt_parts),
                        }
                    )
                    self._in_lang_chip = False

        if self._in_lang_cell and tag_l in {"td", "th"}:
            self._lang_cell_depth -= 1
            if self._lang_cell_depth <= 0:
                self._in_lang_cell = False

        if self._in_edit_cell and tag_l in {"td", "th", "div", "p", "a"}:
            self._edit_cell_depth -= 1
            if self._edit_cell_depth <= 0:
                self._in_edit_cell = False

        if self._in_title_cell:
            if tag_l in {"strong", "b"}:
                self._in_strong = False
            elif tag_l == "span":
                self._in_span = False
            elif tag_l in {"td", "th", "div", "p"}:
                self._title_cell_depth -= 1
                if self._title_cell_depth <= 0:
                    self._in_title_cell = False

        if tag_l in {"th", "td"}:
            if self._in_num_cell:
                self._in_num_cell = False
            if self._in_first_cell:
                self._in_first_cell = False

        if tag_l == "tr":
            self._finalize_row()
            self._in_row = False

    def _finalize_row(self) -> None:
        ep_url_re = re.compile(
            rf"/anime/(?:stream/)?{re.escape(self.slug)}/(?:staffel-\d+|filme)/(?:episode|film)-(\d+)",
            re.IGNORECASE,
        )

        candidates = list(self._row_links)
        if self._row_onclick:
            onclick_m = re.search(r"['\"]([^'\"]+)['\"]", self._row_onclick)
            if onclick_m:
                candidates.insert(0, onclick_m.group(1))

        matched_href = ""
        ep_num: int | None = None
        for href in candidates:
            path = urlparse(href).path
            m = ep_url_re.search(path)
            if m:
                matched_href = path
                ep_num = int(m.group(1))
                break

        if not matched_href and not self._row_has_marker:
            return

        if ep_num is None:
            for candidate in (
                "".join(self._num_cell_parts),
                self._row_ep_num_meta,
                "".join(self._first_cell_parts),
            ):
                m = re.search(r"\d+", candidate or "")
                if m:
                    ep_num = int(m.group(0))
                    break

        if ep_num is None:
            return

        title_de = _WHITESPACE_RE.sub(" ", "".join(self._strong_parts)).strip()
        title_en = _WHITESPACE_RE.sub(" ", "".join(self._span_parts)).strip()
        full_title = _WHITESPACE_RE.sub(" ", "".join(self._title_cell_parts)).strip()

        if not title_de and title_en:
            title_de = title_en
            title_en = ""
        elif not title_de and full_title:
            title_de = full_title

        if not title_de:
            title_de = (
                f"Film {ep_num}"
                if self.season_key in {"filme", "0"}
                else f"Folge {ep_num}"
            )

        if title_en and title_en.lower() == title_de.lower():
            title_en = ""

        langs_by_code: dict[str, dict[str, Any]] = {}
        for chip in self._modern_chips:
            lang = normalize_lang_chip(
                flag_id=chip.get("flag_id", ""),
                title=chip.get("title", ""),
                mode=chip.get("mode", ""),
            )
            if lang and lang["code"] not in langs_by_code:
                langs_by_code[lang["code"]] = lang

        for img in self._legacy_imgs:
            lang = normalize_language(
                src=img.get("src") or img.get("data-src") or "",
                title=img.get("title") or "",
                alt=img.get("alt") or "",
            )
            if lang and lang["code"] not in langs_by_code:
                langs_by_code[lang["code"]] = lang

        for key in self._row_lang_keys:
            lang = normalize_language(lang_key=key)
            if lang and lang["code"] not in langs_by_code:
                langs_by_code[lang["code"]] = lang

        self.rows.append(
            {
                "number": ep_num,
                "title_de": title_de,
                "title_en": title_en,
                "href": matched_href,
                "languages": _sort_languages(list(langs_by_code.values())),
            }
        )


def parse_episodes_html(
    html_text: str,
    slug: str,
    season_key: str,
    base_url: str,
) -> dict[str, Any]:
    """Parse episode table data and per-language counts for a season/movie page."""
    base = normalize_base_url(base_url)
    valid_slug = validate_slug(slug)
    valid_season = validate_season_key(season_key)

    parser = _EpisodesTableParser(valid_slug, valid_season)
    parser.feed(html_text or "")
    parser.close()

    episodes: list[dict[str, Any]] = []
    seen_numbers: set[int] = set()
    language_counts: dict[str, int] = {}

    for row in sorted(parser.rows, key=lambda r: r["number"]):
        if row["number"] in seen_numbers:
            continue
        seen_numbers.add(row["number"])

        if valid_season == "filme":
            default_rel = f"/anime/stream/{valid_slug}/filme/film-{row['number']}"
        else:
            default_rel = f"/anime/{valid_slug}/staffel-{valid_season}/episode-{row['number']}"

        rel_path = row["href"] or default_rel

        for lang in row["languages"]:
            code = lang["code"]
            language_counts[code] = language_counts.get(code, 0) + 1

        episodes.append(
            {
                "number": row["number"],
                "title_de": row["title_de"],
                "title_en": row["title_en"],
                "url": f"{base}{rel_path}",
                "languages": row["languages"],
            }
        )

    is_movies = valid_season in {"filme", "0"}
    return {
        "season": valid_season,
        "label": "Filme" if is_movies else f"Staffel {valid_season}",
        "episode_count": len(episodes),
        "language_counts": language_counts,
        "episodes": episodes,
    }


class _SeriesPageParser(HTMLParser):
    """Extract anime metadata, season navigation, and cover URL from modern or legacy pages."""

    def __init__(self, slug: str) -> None:
        super().__init__(convert_charrefs=True)
        self.slug = slug
        self.title = ""
        self.alt_titles_raw: list[str] = []
        self.description = ""
        self.cover_raw = ""
        self.years_from_meta: list[str] = []
        self.start_date = ""
        self.end_date = ""
        self.genres: list[str] = []
        self.rating_value: float | None = None
        self.rating_count: int | None = None
        self.rating_label = ""
        self.seasons: set[int] = set()
        self.has_staffel_0 = False
        self.has_filme_path = False
        self.saw_modern_links = False
        self.saw_legacy_links = False
        self.active_season: str | None = None
        self.canonical_href = ""

        self._in_title_wrap = False
        self._title_wrap_depth = 0
        self._in_h1 = False
        self._h1_is_hero = False
        self._h1_parts: list[str] = []
        self._first_h1 = ""

        self._in_desc_body = False
        self._desc_body_parts: list[str] = []
        self._in_legacy_desc = False
        self._legacy_desc_parts: list[str] = []

        self._in_cover_box = False
        self._cover_box_depth = 0

        self._in_meta_p = False
        self._in_meta_year_a = False
        self._meta_year_parts: list[str] = []

        self._in_genres = False
        self._genres_depth = 0
        self._in_genre_a = False
        self._genre_parts: list[str] = []

        self._in_start_date = False
        self._start_date_parts: list[str] = []
        self._in_end_date = False
        self._end_date_parts: list[str] = []

        self._in_rating_val = False
        self._rating_val_parts: list[str] = []
        self._in_rating_cnt = False
        self._rating_cnt_parts: list[str] = []

    @staticmethod
    def _classes(attrs: dict[str, str]) -> set[str]:
        return set(attrs.get("class", "").split())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_dict = {k.lower(): (v or "") for k, v in attrs}
        classes = self._classes(attr_dict)

        for alt_key in ("data-alternative-title", "data-alternativetitles"):
            if attr_dict.get(alt_key):
                self.alt_titles_raw.append(attr_dict[alt_key])

        if tag_l == "link" and attr_dict.get("rel", "").lower() == "canonical":
            self.canonical_href = attr_dict.get("href", "")

        if "series-title" in classes:
            self._in_title_wrap = True
            self._title_wrap_depth = 1
        elif self._in_title_wrap:
            self._title_wrap_depth += 1

        if tag_l == "h1":
            self._in_h1 = True
            self._h1_is_hero = "series-hero__title" in classes or self._in_title_wrap
            self._h1_parts = []

        if "data-desc-body" in attr_dict:
            self._in_desc_body = True
            self._desc_body_parts = []

        if "seri_des" in classes:
            full_desc = attr_dict.get("data-full-description", "")
            if full_desc and not self.description:
                self.description = strip_html(full_desc)
            self._in_legacy_desc = True
            self._legacy_desc_parts = []

        if (
            "series-hero__poster" in classes
            or "seriesCoverBox" in classes
            or "seriescoverbox" in attr_dict.get("class", "").lower()
        ):
            self._in_cover_box = True
            self._cover_box_depth = 1
        elif self._in_cover_box:
            self._cover_box_depth += 1

        if tag_l == "img" and self._in_cover_box and not self.cover_raw:
            candidate = attr_dict.get("data-src") or attr_dict.get("src") or ""
            if candidate and not candidate.startswith("data:"):
                self.cover_raw = candidate

        if "series-hero__meta" in classes:
            self._in_meta_p = True

        if "series-hero__likes" in classes and attr_dict.get("title"):
            self.rating_label = strip_html(attr_dict["title"])

        if "genres" in classes or "data-genre-list" in attr_dict:
            self._in_genres = True
            self._genres_depth = 1
        elif self._in_genres:
            self._genres_depth += 1

        itemprop = attr_dict.get("itemprop", "")
        if itemprop == "startDate":
            self._in_start_date = True
            self._start_date_parts = []
        elif itemprop == "endDate":
            self._in_end_date = True
            self._end_date_parts = []
        elif itemprop == "ratingValue":
            val = attr_dict.get("content", "")
            if val:
                self._set_rating_value(val)
            else:
                self._in_rating_val = True
                self._rating_val_parts = []
        elif itemprop == "ratingCount":
            cnt = attr_dict.get("content", "")
            if cnt:
                self._set_rating_count(cnt)
            else:
                self._in_rating_cnt = True
                self._rating_cnt_parts = []

        if tag_l == "a":
            href = attr_dict.get("href", "")
            path = urlparse(href).path

            if self._in_meta_p and path.startswith("/jahr/"):
                self._in_meta_year_a = True
                self._meta_year_parts = []

            if "lang-chip" not in classes and (self._in_genres or "/genre/" in path):
                self._in_genre_a = True
                self._genre_parts = []

            season_m = re.match(
                rf"^/anime/(stream/)?{re.escape(self.slug)}/staffel-(\d+)/?$",
                path,
            )
            if season_m:
                if season_m.group(1):
                    self.saw_legacy_links = True
                else:
                    self.saw_modern_links = True
                num = int(season_m.group(2))
                if num == 0:
                    self.has_staffel_0 = True
                    if "active" in classes and self.active_season is None:
                        self.active_season = "0"
                elif num > 0:
                    self.seasons.add(num)
                    if "active" in classes and self.active_season is None:
                        self.active_season = str(num)
            else:
                filme_m = re.match(
                    rf"^/anime/(stream/)?{re.escape(self.slug)}/filme/?$",
                    path,
                )
                if filme_m:
                    if filme_m.group(1):
                        self.saw_legacy_links = True
                    else:
                        self.saw_modern_links = True
                    self.has_filme_path = True
                    if "active" in classes and self.active_season is None:
                        self.active_season = "filme"

    def handle_data(self, data: str) -> None:
        if self._in_h1:
            self._h1_parts.append(data)
        if self._in_desc_body:
            self._desc_body_parts.append(data)
        if self._in_legacy_desc:
            self._legacy_desc_parts.append(data)
        if self._in_meta_year_a:
            self._meta_year_parts.append(data)
        if self._in_genre_a:
            self._genre_parts.append(data)
        if self._in_start_date:
            self._start_date_parts.append(data)
        if self._in_end_date:
            self._end_date_parts.append(data)
        if self._in_rating_val:
            self._rating_val_parts.append(data)
        if self._in_rating_cnt:
            self._rating_cnt_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()

        if tag_l == "h1" and self._in_h1:
            text = _WHITESPACE_RE.sub(" ", "".join(self._h1_parts)).strip()
            if text:
                if self._h1_is_hero and not self.title:
                    self.title = text
                elif not self._first_h1:
                    self._first_h1 = text
            self._in_h1 = False
            self._h1_is_hero = False

        if self._in_title_wrap:
            self._title_wrap_depth -= 1
            if self._title_wrap_depth <= 0:
                self._in_title_wrap = False

        if self._in_desc_body and tag_l == "span":
            body_text = _WHITESPACE_RE.sub(" ", "".join(self._desc_body_parts)).strip()
            if body_text:
                self.description = body_text
            self._in_desc_body = False

        if self._in_legacy_desc and tag_l in {"p", "div", "span"}:
            if not self.description:
                self.description = _WHITESPACE_RE.sub(" ", "".join(self._legacy_desc_parts)).strip()
            self._in_legacy_desc = False

        if self._in_cover_box:
            self._cover_box_depth -= 1
            if self._cover_box_depth <= 0:
                self._in_cover_box = False

        if tag_l == "a" and self._in_meta_year_a:
            y = _WHITESPACE_RE.sub(" ", "".join(self._meta_year_parts)).strip()
            if y and y not in self.years_from_meta:
                self.years_from_meta.append(y)
            self._in_meta_year_a = False

        if tag_l == "p" and self._in_meta_p:
            self._in_meta_p = False

        if tag_l == "a" and self._in_genre_a:
            genre = _WHITESPACE_RE.sub(" ", "".join(self._genre_parts)).strip()
            if genre and genre not in self.genres:
                self.genres.append(genre)
            self._in_genre_a = False

        if self._in_genres:
            self._genres_depth -= 1
            if self._genres_depth <= 0:
                self._in_genres = False

        if self._in_start_date:
            self.start_date = _WHITESPACE_RE.sub(" ", "".join(self._start_date_parts)).strip()
            self._in_start_date = False
        if self._in_end_date:
            self.end_date = _WHITESPACE_RE.sub(" ", "".join(self._end_date_parts)).strip()
            self._in_end_date = False
        if self._in_rating_val:
            self._set_rating_value("".join(self._rating_val_parts))
            self._in_rating_val = False
        if self._in_rating_cnt:
            self._set_rating_count("".join(self._rating_cnt_parts))
            self._in_rating_cnt = False

    def _set_rating_value(self, raw: str) -> None:
        try:
            self.rating_value = float(raw.strip().replace(",", "."))
        except ValueError:
            pass

    def _set_rating_count(self, raw: str) -> None:
        digits = re.sub(r"[^\d]", "", raw or "")
        if digits:
            self.rating_count = int(digits)


def _normalize_cover_path(raw_cover: str, base_url: str) -> str | None:
    if not raw_cover:
        return None
    cleaned = raw_cover.strip()
    parsed = urlparse(cleaned)
    base_host = urlparse(base_url).netloc.lower()
    if parsed.scheme in {"http", "https"}:
        if parsed.netloc.lower() != base_host:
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


def _format_rating_label(raw_title: str) -> str:
    m = re.search(r"(\d+\s*%)\s*von\s*([\d.]+)\s*Bewertungen", raw_title, re.IGNORECASE)
    if m:
        return f"{m.group(1)} ({m.group(2)} Bewertungen)"
    return raw_title


def parse_series_html(html_text: str, slug: str, base_url: str) -> dict[str, Any]:
    """Parse an anime series overview page including metadata and initial season."""
    base = normalize_base_url(base_url)
    valid_slug = validate_slug(slug)

    parser = _SeriesPageParser(valid_slug)
    parser.feed(html_text or "")
    parser.close()

    title = parser.title or parser._first_h1 or valid_slug
    alt_titles: list[str] = []
    seen_alt: set[str] = set()
    for raw_alt in parser.alt_titles_raw:
        for item in _split_alt_titles(raw_alt, title):
            low = item.lower()
            if low not in seen_alt:
                seen_alt.add(low)
                alt_titles.append(item)

    seasons = sorted(parser.seasons)
    has_movies = parser.has_staffel_0 or parser.has_filme_path
    movies_season_key = (
        "0" if parser.has_staffel_0 else ("filme" if parser.has_filme_path else None)
    )

    years = ""
    if parser.years_from_meta:
        years = (
            f"{parser.years_from_meta[0]} – {parser.years_from_meta[-1]}"
            if len(parser.years_from_meta) > 1 and parser.years_from_meta[0] != parser.years_from_meta[-1]
            else parser.years_from_meta[0]
        )
    elif parser.start_date and parser.end_date and parser.start_date != parser.end_date:
        years = f"{parser.start_date} – {parser.end_date}"
    elif parser.start_date:
        years = parser.start_date
    elif parser.end_date:
        years = parser.end_date

    rating = None
    if parser.rating_label:
        rating = {"label": _format_rating_label(parser.rating_label)}
    elif parser.rating_value is not None:
        rating = {
            "value": parser.rating_value,
            "count": parser.rating_count,
        }

    initial_season_key = parser.active_season
    if initial_season_key is None and parser.canonical_href:
        canon_path = urlparse(parser.canonical_href).path
        m = re.search(
            rf"/anime/(?:stream/)?{re.escape(valid_slug)}/(staffel-(\d+)|filme)/?$",
            canon_path,
        )
        if m:
            initial_season_key = "filme" if m.group(1) == "filme" else m.group(2)

    if initial_season_key is None:
        if 1 in seasons:
            initial_season_key = "1"
        elif seasons:
            initial_season_key = str(seasons[0])
        elif movies_season_key is not None:
            initial_season_key = movies_season_key

    initial_season = None
    if initial_season_key is not None:
        parsed_ep = parse_episodes_html(html_text, valid_slug, initial_season_key, base)
        if parsed_ep["episode_count"] > 0 or seasons or has_movies:
            initial_season = parsed_ep

    path_prefix = "/anime/stream/" if (parser.saw_legacy_links and not parser.saw_modern_links) else "/anime/"

    return {
        "slug": valid_slug,
        "title": title,
        "alternative_titles": alt_titles,
        "description": parser.description,
        "cover_path": _normalize_cover_path(parser.cover_raw, base),
        "years": years,
        "genres": parser.genres,
        "rating": rating,
        "url": f"{base}{path_prefix}{valid_slug}",
        "seasons": seasons,
        "has_movies": has_movies,
        "movies_season_key": movies_season_key,
        "initial_season_key": initial_season_key,
        "initial_season": initial_season,
    }


def _filter_catalog_entries(catalog: list[dict[str, Any]], query: str, limit: int = 40) -> list[dict[str, Any]]:
    q = query.strip().lower()
    if not q:
        return []

    scored: list[tuple[int, str, dict[str, Any]]] = []
    for item in catalog:
        title = item.get("title", "")
        title_l = title.lower()
        slug_l = item.get("slug", "").lower()
        alts_l = [a.lower() for a in item.get("alternative_titles", [])]

        if title_l == q or any(a == q for a in alts_l):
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


class AniworldClient:
    """Thread-safe, caching read-only HTTP client for AniWorld.to."""

    CATALOG_TTL = 1800.0
    SEARCH_TTL = 300.0
    SERIES_TTL = 600.0
    SEASON_TTL = 600.0
    COVER_TTL = 3600.0

    def __init__(
        self,
        default_base_url: str = DEFAULT_BASE_URL,
        session: requests.Session | None = None,
        timeout: tuple[int, int] = DEFAULT_TIMEOUT,
    ) -> None:
        self.default_base_url = normalize_base_url(default_base_url)
        self.timeout = timeout
        self._cache = TTLCache()
        self._session = session or requests.Session()
        if session is None:
            self._session.headers.update(
                {
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    ),
                    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
                }
            )

    def clear_cache(self) -> None:
        """Clear all cached responses."""
        self._cache.clear()

    def _resolve_base(self, base_url: str | None) -> str:
        if base_url is None or not base_url.strip():
            return self.default_base_url
        return normalize_base_url(base_url)

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | None = None,
    ) -> requests.Response:
        try:
            response = self._session.request(
                method,
                url,
                params=params,
                headers=headers,
                data=data,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise AniworldNetworkError(
                f"Verbindung zu {urlparse(url).netloc} fehlgeschlagen: {exc}"
            ) from exc

        body_preview = response.text if isinstance(response.text, str) else ""
        if detect_challenge(response.status_code, body_preview):
            raise AniworldBlockedError(
                "Die Seite hat einen Bot- oder CAPTCHA-Schutz (z. B. Cloudflare) vorgeschaltet. "
                "Dieses Tool umgeht keinen Schutz und kann die Daten aktuell nicht automatisch laden."
            )

        if response.status_code == 404:
            raise AniworldNotFoundError("Der angeforderte Eintrag wurde auf AniWorld nicht gefunden (404).")

        if response.status_code >= 400:
            raise AniworldNetworkError(
                f"AniWorld antwortete mit HTTP-Status {response.status_code}."
            )

        return response

    def get_catalog(self, base_url: str | None = None, refresh: bool = False) -> list[dict[str, Any]]:
        """Fetch and cache the full A-Z anime catalog from /animes."""
        base = self._resolve_base(base_url)
        cache_key = ("catalog", base)
        if not refresh:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        response = self._request("GET", f"{base}/animes", headers={"Referer": f"{base}/"})
        entries = parse_catalog_html(response.text, base)
        self._cache.set(cache_key, entries, self.CATALOG_TTL)
        return entries

    def search(
        self,
        query: str,
        base_url: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Search AniWorld via /api/search/suggest with legacy and A-Z catalog fallbacks."""
        cleaned = (query or "").strip()
        if not cleaned:
            raise ValueError("Bitte gib einen Suchbegriff ein.")

        base = self._resolve_base(base_url)
        cache_key = ("search", base, cleaned.lower())
        if not refresh:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        results: list[dict[str, Any]] = []
        source = "suggest"
        last_error: AniworldError | None = None

        # 1. Modern 2026 endpoint: GET /api/search/suggest?term=...
        try:
            response = self._request(
                "GET",
                f"{base}/api/search/suggest",
                params={"term": cleaned},
                headers={"Referer": f"{base}/suche"},
            )
            results = parse_suggest_json(response.json(), base)
            last_error = None
        except AniworldBlockedError:
            raise
        except (AniworldError, ValueError) as exc:
            if isinstance(exc, AniworldError):
                last_error = exc

        # 2. Legacy mirror endpoint: POST /ajax/search (only if suggest failed)
        if not results and last_error is not None:
            try:
                response = self._request(
                    "POST",
                    f"{base}/ajax/search",
                    headers={
                        "X-Requested-With": "XMLHttpRequest",
                        "Referer": f"{base}/search",
                    },
                    data={"keyword": cleaned},
                )
                text = response.text or ""
                stripped = text.lstrip()
                if stripped.startswith("[") or stripped.startswith("{"):
                    try:
                        results = parse_search_json(response.json(), base)
                    except ValueError:
                        results = parse_search_html(text, base)
                else:
                    results = parse_search_html(text, base)
                source = "ajax"
                last_error = None
            except AniworldBlockedError:
                raise
            except AniworldError as exc:
                last_error = exc

        # 3. A-Z catalog fallback (/animes)
        if not results:
            try:
                catalog = self.get_catalog(base_url=base, refresh=refresh)
                results = _filter_catalog_entries(catalog, cleaned)
                source = "catalog_fallback"
                last_error = None
            except AniworldBlockedError:
                raise
            except AniworldError:
                if last_error is not None:
                    raise last_error
                raise

        payload = {
            "query": cleaned,
            "base_url": base,
            "source": source,
            "count": len(results),
            "results": results,
        }
        self._cache.set(cache_key, payload, self.SEARCH_TTL)
        return payload

    def get_series(
        self,
        slug: str,
        base_url: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Fetch metadata, seasons, and initial season episodes for an anime slug."""
        valid_slug = validate_slug(slug)
        base = self._resolve_base(base_url)
        cache_key = ("series", base, valid_slug)
        if not refresh:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        response = None
        for rel in (f"anime/{valid_slug}", f"anime/stream/{valid_slug}"):
            try:
                url = urljoin(f"{base}/", rel)
                response = self._request("GET", url, headers={"Referer": f"{base}/"})
                break
            except AniworldNotFoundError:
                continue

        if response is None:
            raise AniworldNotFoundError("Der angeforderte Eintrag wurde auf AniWorld nicht gefunden (404).")

        series = parse_series_html(response.text, valid_slug, base)
        self._cache.set(cache_key, series, self.SERIES_TTL)

        initial = series.get("initial_season")
        if initial and series.get("initial_season_key"):
            self._cache.set(
                ("season", base, valid_slug, series["initial_season_key"]),
                initial,
                self.SEASON_TTL,
            )

        return series

    def get_season(
        self,
        slug: str,
        season_key: str,
        base_url: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Fetch episode and language availability for a specific season or 'filme'."""
        valid_slug = validate_slug(slug)
        valid_season = validate_season_key(season_key)
        base = self._resolve_base(base_url)
        cache_key = ("season", base, valid_slug, valid_season)
        if not refresh:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        if valid_season == "0":
            candidates = [
                f"{base}/anime/{valid_slug}/staffel-0",
                f"{base}/anime/stream/{valid_slug}/filme",
            ]
        elif valid_season == "filme":
            candidates = [
                f"{base}/anime/{valid_slug}/staffel-0",
                f"{base}/anime/{valid_slug}/filme",
                f"{base}/anime/stream/{valid_slug}/filme",
            ]
        else:
            candidates = [
                f"{base}/anime/{valid_slug}/staffel-{valid_season}",
                f"{base}/anime/stream/{valid_slug}/staffel-{valid_season}",
            ]

        response = None
        for url in candidates:
            try:
                response = self._request(
                    "GET",
                    url,
                    headers={"Referer": f"{base}/anime/{valid_slug}"},
                )
                break
            except AniworldNotFoundError:
                continue

        if response is None:
            raise AniworldNotFoundError("Die angeforderte Staffel wurde auf AniWorld nicht gefunden (404).")

        season_data = parse_episodes_html(response.text, valid_slug, valid_season, base)
        self._cache.set(cache_key, season_data, self.SEASON_TTL)
        return season_data

    def fetch_cover(
        self,
        path: str,
        base_url: str | None = None,
    ) -> tuple[bytes, str]:
        """Fetch an image asset under /media/images/ or /public/ from the configured base URL."""
        valid_path = validate_cover_path(path)
        base = self._resolve_base(base_url)
        cache_key = ("cover", base, valid_path)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        url = f"{base}{valid_path}"
        response = self._request("GET", url, headers={"Referer": f"{base}/"})
        content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if not content_type.startswith("image/"):
            raise AniworldNotFoundError("Cover-Datei ist kein gültiges Bild.")

        result = (response.content, content_type)
        self._cache.set(cache_key, result, self.COVER_TTL)
        return result
