"""Resolve AniWorld episode pages into per-language prioritized hoster URLs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

from i18n import AppValueError
from tools.ui.aniworld_client import (
    AniworldBlockedError,
    AniworldNetworkError,
    AniworldNotFoundError,
    detect_challenge,
    normalize_lang_chip,
    normalize_language,
)

from .config import DEFAULT_USER_AGENT, AppConfig, get_language_profile

_IGNORED_IFRAME_SUBSTRINGS = (
    "about:blank",
    "doubleclick.",
    "googlesyndication.",
    "googletagmanager.",
    "facebook.com/plugins",
    "twitter.com/widgets",
    "captcha",
    "recaptcha",
    "hcaptcha",
    "challenges.cloudflare.com",
)

_REDIRECT_PATH_RE = re.compile(r"/(?:redirect|r|watch|embed)/", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


@dataclass(frozen=True)
class HosterCandidate:
    """Single resolved hoster link candidate for a specific language."""

    lang_code: str
    hoster: str
    url: str


@dataclass(frozen=True)
class EpisodeSources:
    """All hoster candidates parsed from an AniWorld episode page."""

    episode_url: str
    by_language: dict[str, list[HosterCandidate]]
    used_direct_fallback: bool = False


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return _WHITESPACE_RE.sub(" ", value).strip()


def _normalize_hoster_name(raw: str | None, fallback_url: str = "") -> str:
    cleaned = _clean_text(raw)
    if cleaned:
        return cleaned
    if fallback_url:
        host = (urlparse(fallback_url).hostname or "").strip().lower()
        if host.startswith("www."):
            host = host[4:]
        if host:
            return host.split(".", 1)[0]
    return "unknown"


def _provider_name_from_img(attrs: dict[str, str]) -> str:
    for key in ("alt", "title"):
        val = _clean_text(attrs.get(key))
        if val:
            return val
    src = attrs.get("src") or attrs.get("data-src") or ""
    if "/providers/" in src.lower():
        filename = src.rsplit("/", 1)[-1].split("?", 1)[0]
        stem = filename.rsplit(".", 1)[0]
        if stem:
            return stem
    return ""


def _lang_from_attrs(
    attrs: dict[str, str],
    lang_key_map: dict[str, str],
) -> str | None:
    lang_key = (attrs.get("data-lang-key") or "").strip()
    if lang_key:
        if lang_key in lang_key_map:
            return lang_key_map[lang_key]
        desc = normalize_language(lang_key=lang_key)
        if desc and desc.get("code"):
            return str(desc["code"])

    for attr_name in ("data-language", "data-lang", "data-audio-lang"):
        raw = (attrs.get(attr_name) or "").strip()
        if not raw:
            continue
        raw_l = raw.lower()
        if raw_l in {"ger-dub", "ger-sub", "eng-sub", "eng-dub", "jap-dub", "eng-ger-sub"}:
            return raw_l
        if raw_l.isdigit():
            if raw_l in lang_key_map:
                return lang_key_map[raw_l]
            desc = normalize_language(lang_key=raw_l)
            if desc and desc.get("code"):
                return str(desc["code"])
        desc = normalize_language(title=raw)
        if desc and desc.get("code") and desc["code"] != "unknown":
            return str(desc["code"])
    return None


def _is_candidate_target_url(raw_url: str, *, is_explicit_data_attr: bool) -> bool:
    cleaned = raw_url.strip()
    if not cleaned or cleaned.startswith(("#", "javascript:", "mailto:", "data:")):
        return False
    if is_explicit_data_attr:
        return True
    parsed = urlparse(cleaned)
    if _REDIRECT_PATH_RE.search(parsed.path or ""):
        return True
    return False


def _is_usable_iframe_url(raw_url: str, base_url: str) -> str | None:
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    full = urljoin(base_url, cleaned)
    parsed = urlparse(full)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    lower = full.lower()
    if any(marker in lower for marker in _IGNORED_IFRAME_SUBSTRINGS):
        return None
    return full


class _EpisodeHosterParser(HTMLParser):
    """Parse legacy and modern AniWorld episode pages for hoster redirect links."""

    def __init__(self, episode_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.episode_url = episode_url
        self.lang_key_map: dict[str, str] = {}
        self.raw_candidates: list[tuple[str, str, str]] = []
        self.iframe_urls: list[str] = []

        self._stack: list[dict[str, object]] = []
        self._active_entry: dict[str, object] | None = None
        self._active_entry_depth = 0
        self._in_h4 = False
        self._h4_parts: list[str] = []

        # Modern .lang-chip tracking
        self._chip_depth = 0
        self._chip_mode = ""
        self._chip_title = ""
        self._chip_flag_id = ""
        self._chip_in_txt = False
        self._chip_txt_parts: list[str] = []
        self._last_chip_lang: str | None = None
        self._last_chip_container_depth: int | None = None

    def _current_inherited_lang(self) -> str | None:
        for frame in reversed(self._stack):
            lang = frame.get("lang")
            if isinstance(lang, str) and lang:
                return lang
        return None

    def _finalize_entry(self, entry: dict[str, object]) -> None:
        target = str(entry.get("target") or "").strip()
        if not target:
            return
        full_url = urljoin(self.episode_url, target)
        parsed = urlparse(full_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return

        lang_code = str(entry.get("lang") or "default").strip() or "default"
        hoster_raw = (
            str(entry.get("hoster_attr") or "")
            or str(entry.get("hoster_h4") or "")
            or str(entry.get("hoster_img") or "")
            or _clean_text("".join(entry.get("text_parts", [])))  # type: ignore[arg-type]
        )
        hoster = _normalize_hoster_name(hoster_raw, fallback_url=full_url)
        self.raw_candidates.append((lang_code, hoster, full_url))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_dict = {k.lower(): (v or "") for k, v in attrs}
        classes = set(attr_dict.get("class", "").split())

        if tag_l == "iframe":
            raw_src = attr_dict.get("src") or attr_dict.get("data-src") or ""
            usable = _is_usable_iframe_url(raw_src, self.episode_url)
            if usable:
                self.iframe_urls.append(usable)
            return

        # Record legacy language key mappings from changeLanguageBox images
        if tag_l == "img" and attr_dict.get("data-lang-key"):
            key = attr_dict["data-lang-key"].strip()
            desc = normalize_language(
                src=attr_dict.get("src", ""),
                title=attr_dict.get("title", ""),
                alt=attr_dict.get("alt", ""),
                lang_key=key,
            )
            if key and desc and desc.get("code"):
                self.lang_key_map[key] = str(desc["code"])

        # Track modern .lang-chip elements
        if tag_l == "span" and "lang-chip" in classes and self._chip_depth == 0:
            self._chip_depth = 1
            self._chip_mode = (
                "dub"
                if "lang-chip--dub" in classes
                else ("sub" if "lang-chip--sub" in classes else "")
            )
            self._chip_title = ""
            self._chip_flag_id = ""
            self._chip_in_txt = False
            self._chip_txt_parts = []
        elif self._chip_depth > 0:
            if tag_l not in _VOID_TAGS:
                self._chip_depth += 1
            if tag_l == "span" and "lang-chip__txt" in classes:
                self._chip_in_txt = True
            elif tag_l == "svg" and attr_dict.get("title"):
                self._chip_title = attr_dict["title"]
            elif tag_l == "use":
                href = attr_dict.get("href") or attr_dict.get("xlink:href") or ""
                if href:
                    self._chip_flag_id = href

        explicit_lang = _lang_from_attrs(attr_dict, self.lang_key_map)
        if explicit_lang is None and self._active_entry is None:
            if (
                self._last_chip_lang
                and self._last_chip_container_depth is not None
                and len(self._stack) >= self._last_chip_container_depth
            ):
                explicit_lang = self._last_chip_lang

        # Detect hoster link candidates
        target = ""
        is_data_target = False
        for key in ("data-link-target", "data-play-url", "data-redirect", "data-embed-url", "data-url"):
            val = (attr_dict.get(key) or "").strip()
            if val:
                target = val
                is_data_target = True
                break
        if not target and tag_l == "a":
            href = (attr_dict.get("href") or "").strip()
            if _is_candidate_target_url(href, is_explicit_data_attr=False):
                target = href

        if self._active_entry is None and target and _is_candidate_target_url(target, is_explicit_data_attr=is_data_target):
            hoster_attr = (
                attr_dict.get("data-provider")
                or attr_dict.get("data-hoster")
                or attr_dict.get("data-host")
                or attr_dict.get("title")
                or ""
            )
            entry: dict[str, object] = {
                "target": target,
                "lang": explicit_lang or self._current_inherited_lang() or "default",
                "hoster_attr": _clean_text(hoster_attr),
                "hoster_h4": "",
                "hoster_img": "",
                "text_parts": [],
            }
            if tag_l in _VOID_TAGS:
                self._finalize_entry(entry)
            else:
                self._active_entry = entry
                self._active_entry_depth = len(self._stack) + 1
        elif self._active_entry is not None:
            if tag_l == "h4":
                self._in_h4 = True
                self._h4_parts = []
            elif tag_l == "img" and not self._active_entry.get("hoster_img"):
                provider = _provider_name_from_img(attr_dict)
                if provider:
                    self._active_entry["hoster_img"] = provider

        if tag_l not in _VOID_TAGS:
            self._stack.append({"tag": tag_l, "lang": explicit_lang})

    def handle_data(self, data: str) -> None:
        if self._chip_in_txt:
            self._chip_txt_parts.append(data)
        if self._active_entry is not None:
            if self._in_h4:
                self._h4_parts.append(data)
            self._active_entry["text_parts"].append(data)  # type: ignore[union-attr]

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in _VOID_TAGS:
            return

        if tag_l == "h4" and self._in_h4:
            self._in_h4 = False
            if self._active_entry is not None and not self._active_entry.get("hoster_h4"):
                self._active_entry["hoster_h4"] = _clean_text("".join(self._h4_parts))

        if self._chip_depth > 0:
            self._chip_depth -= 1
            if tag_l == "span" and self._chip_in_txt:
                self._chip_in_txt = False
            if self._chip_depth == 0:
                mode = self._chip_mode or _clean_text("".join(self._chip_txt_parts))
                desc = normalize_lang_chip(
                    flag_id=self._chip_flag_id,
                    title=self._chip_title,
                    mode=mode,
                )
                if desc and desc.get("code"):
                    self._last_chip_lang = str(desc["code"])
                    self._last_chip_container_depth = max(0, len(self._stack) - 1)
                self._chip_mode = ""
                self._chip_title = ""
                self._chip_flag_id = ""
                self._chip_txt_parts = []

        if self._active_entry is not None and len(self._stack) == self._active_entry_depth:
            self._finalize_entry(self._active_entry)
            self._active_entry = None
            self._active_entry_depth = 0

        if self._stack:
            self._stack.pop()

        if (
            self._last_chip_container_depth is not None
            and len(self._stack) < self._last_chip_container_depth
        ):
            self._last_chip_lang = None
            self._last_chip_container_depth = None


def _hoster_rank(hoster: str, preferred_hosters: tuple[str, ...]) -> tuple[int, str]:
    hoster_l = hoster.lower()
    for idx, pref in enumerate(preferred_hosters):
        if pref.lower() in hoster_l:
            return (idx, hoster_l)
    return (len(preferred_hosters), hoster_l)


def parse_episode_hosters_html(
    html_text: str,
    episode_url: str,
    preferred_hosters: tuple[str, ...] = (),
) -> dict[str, list[HosterCandidate]]:
    """Parse an episode HTML page into deduplicated, hoster-sorted candidates per language."""
    parser = _EpisodeHosterParser(episode_url)
    parser.feed(html_text or "")
    parser.close()

    grouped: dict[str, list[HosterCandidate]] = {}
    seen_per_lang: dict[str, set[str]] = {}

    for raw_lang, hoster, url in parser.raw_candidates:
        lang = parser.lang_key_map.get(raw_lang, raw_lang)
        seen = seen_per_lang.setdefault(lang, set())
        if url in seen:
            continue
        seen.add(url)
        grouped.setdefault(lang, []).append(HosterCandidate(lang_code=lang, hoster=hoster, url=url))

    if not grouped and parser.iframe_urls:
        seen_iframe: set[str] = set()
        candidates: list[HosterCandidate] = []
        for url in parser.iframe_urls:
            if url in seen_iframe:
                continue
            seen_iframe.add(url)
            candidates.append(
                HosterCandidate(
                    lang_code="default",
                    hoster=_normalize_hoster_name("", fallback_url=url),
                    url=url,
                )
            )
        if candidates:
            grouped["default"] = candidates

    if preferred_hosters:
        for lang, items in grouped.items():
            grouped[lang] = sorted(
                items,
                key=lambda c: _hoster_rank(c.hoster, preferred_hosters),
            )

    return grouped


def select_target_languages(
    by_language: dict[str, list[HosterCandidate]],
    config: AppConfig,
) -> list[str]:
    """Select ordered language codes to fetch and optionally merge."""
    available = [code for code, items in by_language.items() if items]
    if not available:
        return []

    ordered_matches = [code for code in config.preferred_languages if code in available]
    if config.download_all_languages:
        # Keep preferred order first (so clean dubs win video ties), then add every extra language.
        candidates = ordered_matches + [
            code for code in sorted(available) if code not in config.preferred_languages
        ]
        if not config.deduplicate_audio_languages:
            return candidates
        selected_all: list[str] = []
        seen_audio_all: set[str] = set()
        for code in candidates:
            profile = get_language_profile(code)
            if profile.audio_iso != "und":
                if profile.audio_iso in seen_audio_all:
                    continue
                seen_audio_all.add(profile.audio_iso)
            selected_all.append(code)
        return selected_all or candidates

    if not config.merge_languages:
        return [ordered_matches[0]] if ordered_matches else [available[0]]

    if not ordered_matches:
        return [available[0]]

    selected: list[str] = []
    seen_audio_iso: set[str] = set()
    for code in ordered_matches:
        profile = get_language_profile(code)
        if config.deduplicate_audio_languages and profile.audio_iso != "und":
            if profile.audio_iso in seen_audio_iso:
                continue
            seen_audio_iso.add(profile.audio_iso)
        selected.append(code)

    return selected or [ordered_matches[0]]


def resolve_episode_sources(
    episode_url: str,
    config: AppConfig,
    *,
    session: requests.Session | None = None,
) -> EpisodeSources:
    """Fetch an AniWorld episode page and return resolved per-language hoster candidates."""
    cleaned_url = (episode_url or "").strip()
    parsed = urlparse(cleaned_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppValueError(
            "errors.resolver.invalid_episode_url",
            f"Invalid episode URL: {episode_url!r}",
            {"url": repr(episode_url)},
        )

    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        "Referer": f"{parsed.scheme}://{parsed.netloc}/",
    }

    try:
        if session is not None:
            response = session.get(cleaned_url, headers=headers, timeout=config.request_timeout)
        else:
            with requests.Session() as http:
                response = http.get(cleaned_url, headers=headers, timeout=config.request_timeout)
    except requests.RequestException as exc:
        raise AniworldNetworkError(
            f"Connection to {parsed.netloc} failed: {exc}",
            code="errors.aniworld.network",
            params={"host": parsed.netloc, "detail": str(exc)},
        ) from exc

    body = response.text if isinstance(response.text, str) else ""
    if detect_challenge(response.status_code, body):
        raise AniworldBlockedError(
            "Bot or CAPTCHA protection detected (e.g. Cloudflare). This tool does not bypass protections.",
            code="errors.aniworld.blocked",
        )
    if response.status_code == 404:
        raise AniworldNotFoundError(
            "The requested episode was not found on AniWorld (404).",
            code="errors.aniworld.episode_not_found",
        )
    if response.status_code >= 400:
        raise AniworldNetworkError(
            f"AniWorld responded with HTTP status {response.status_code}.",
            code="errors.aniworld.http_status",
            params={"status": response.status_code},
        )

    grouped = parse_episode_hosters_html(body, cleaned_url, config.preferred_hosters)
    if not grouped:
        return EpisodeSources(
            episode_url=cleaned_url,
            by_language={"default": [HosterCandidate("default", "direct", cleaned_url)]},
            used_direct_fallback=True,
        )

    return EpisodeSources(
        episode_url=cleaned_url,
        by_language=grouped,
        used_direct_fallback=False,
    )
