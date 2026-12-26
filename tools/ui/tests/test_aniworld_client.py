"""Unit tests for aniworld_client parsing, validation, caching, and fallbacks."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.ui.aniworld_client import (
    AniworldBlockedError,
    AniworldClient,
    AniworldNetworkError,
    AniworldNotFoundError,
    detect_challenge,
    normalize_base_url,
    normalize_lang_chip,
    normalize_language,
    parse_browse_html,
    parse_catalog_html,
    parse_episodes_html,
    parse_search_html,
    parse_search_json,
    parse_series_html,
    parse_suggest_json,
    validate_cover_path,
    validate_season_key,
    validate_slug,
)

SAMPLE_MODERN_SERIES_HTML = """
<!DOCTYPE html>
<html lang="de">
<head>
  <link rel="canonical" href="https://aniworld.to/anime/attack-on-titan/staffel-1">
</head>
<body>
  <div class="series-hero mb-3">
    <div class="series-hero__poster">
      <picture>
        <img
          data-src="/media/images/channel/desktop/attack-on-titan-lw0pjwa9?format=jpg"
          src="data:image/gif;base64,R0lGODlhAQABAIAAAP///w=="
          alt="Attack on Titan">
      </picture>
    </div>
    <div class="series-hero__head">
      <h1 class="series-hero__title fw-bold">Attack on Titan</h1>
      <p class="series-hero__meta">
        <a href="/jahr/2013">2013</a> – <a href="/jahr/2023">2023</a>
        <span data-genre-list>
          <a href="/genre/actiondrama">Actiondrama</a>,
          <a href="/genre/action">Action</a>
        </span>
        <span class="series-hero__likes" title="95 % von 17.380 Bewertungen mögen die Serie"></span>
      </p>
      <a href="/genre/ger" class="lang-chip lang-chip--dub">DUB</a>
      <p class="series-desc" data-desc-text>
        <span data-desc-body>Vor mehreren hundert Jahren wurde die Menschheit bedroht.</span>
        <button type="button" class="series-desc__more">mehr</button>
      </p>
    </div>
  </div>
  <nav>
    <a href="/anime/attack-on-titan/staffel-0">Filme</a>
    <a class="active" href="/anime/attack-on-titan/staffel-1">1</a>
    <a href="/anime/attack-on-titan/staffel-2">2</a>
  </nav>
  <table class="table episode-table">
    <tbody>
      <tr class="episode-row" onclick="window.location='/anime/attack-on-titan/staffel-1/episode-1'">
        <th scope="row" class="episode-number-cell">1</th>
        <td class="episode-title-cell">
          <strong class="episode-title-ger">An dich in 2000 Jahren</strong>
          <span class="episode-title-eng">To You, in 2000 Years</span>
        </td>
        <td class="episode-watch-cell">
          <img src="/storage/providers/voe.svg" alt="VOE" title="VOE">
        </td>
        <td class="episode-language-cell">
          <span class="lang-chips">
            <span class="lang-chip lang-chip--dub">
              <svg title="Deutsch"><use href="#icon-flag-german"></use></svg>
              <span class="lang-chip__txt">DUB</span>
            </span>
            <span class="lang-chip lang-chip--sub">
              <svg title="Deutsch"><use href="#icon-flag-german"></use></svg>
              <span class="lang-chip__txt">SUB</span>
            </span>
            <span class="lang-chip lang-chip--sub">
              <svg title="Englisch"><use href="#icon-flag-english"></use></svg>
              <span class="lang-chip__txt">SUB</span>
            </span>
          </span>
        </td>
      </tr>
      <tr class="episode-row" onclick="window.location='/anime/attack-on-titan/staffel-1/episode-2'">
        <th scope="row" class="episode-number-cell">2</th>
        <td class="episode-title-cell">
          <strong class="episode-title-ger"></strong>
          <span class="episode-title-eng">That Day</span>
        </td>
        <td class="episode-watch-cell">
          <img src="/storage/providers/filemoon.svg" alt="Filemoon" title="Filemoon">
        </td>
        <td class="episode-language-cell">
          <span class="lang-chips">
            <span class="lang-chip lang-chip--dub">
              <svg title="Englisch"><use href="#icon-flag-english"></use></svg>
              <span class="lang-chip__txt">DUB</span>
            </span>
          </span>
        </td>
      </tr>
    </tbody>
  </table>
</body>
</html>
"""

SAMPLE_LEGACY_SERIES_HTML = """
<!DOCTYPE html>
<html lang="de">
<head>
  <link rel="canonical" href="https://aniworld.to/anime/stream/legacy-show/staffel-1">
</head>
<body>
  <div class="seriesCoverBox">
    <img src="/public/img/placeholder.png" data-src="/public/img/cover/legacy.jpg" alt="Cover">
  </div>
  <div class="series-title">
    <h1 data-alternative-title="Legacy Alt, Other Name">Legacy Show</h1>
  </div>
  <span itemprop="startDate">2018</span> - <span itemprop="endDate">2020</span>
  <div class="genres">
    <a href="/genre/drama">Drama</a>
  </div>
  <div itemprop="aggregateRating">
    <meta itemprop="ratingValue" content="4.5">
    <meta itemprop="ratingCount" content="321">
  </div>
  <p class="seri_des" data-full-description="Vollständige Legacy-Beschreibung.">Kurz...</p>
  <div class="hosterSiteDirectNav" id="stream">
    <ul>
      <li><a class="active" href="/anime/stream/legacy-show/staffel-1">1</a></li>
      <li><a href="/anime/stream/legacy-show/filme">Filme</a></li>
    </ul>
  </div>
  <table class="seasonEpisodesList">
    <tbody>
      <tr data-episode-season-id="101">
        <td><a href="/anime/stream/legacy-show/staffel-1/episode-1">Folge 1</a></td>
        <td class="seasonEpisodeTitle">
          <a href="/anime/stream/legacy-show/staffel-1/episode-1">
            <strong>Folge Eins</strong>
            <span>Episode One</span>
          </a>
        </td>
        <td class="editFunctions">
          <img class="flag" src="/public/img/german.svg" title="Deutsch" alt="Deutsch">
          <img class="flag" src="/public/img/japanese-german.svg" title="Mit deutschen Untertiteln" alt="GerSub">
        </td>
      </tr>
    </tbody>
  </table>
</body>
</html>
"""

SAMPLE_MOVIES_HTML = """
<div class="series-hero">
  <h1 class="series-hero__title">Solo Movie</h1>
</div>
<nav>
  <a href="/anime/solo-movie/staffel-0">Filme</a>
</nav>
<table class="table episode-table">
  <tr class="episode-row" onclick="window.location='/anime/solo-movie/staffel-0/episode-1'">
    <th class="episode-number-cell">1</th>
    <td class="episode-title-cell">
      <strong class="episode-title-ger">Folge 01</strong>
      <span class="episode-title-eng">The Crimson Bow</span>
    </td>
    <td class="episode-language-cell">
      <span class="lang-chip lang-chip--dub">
        <svg title="Deutsch"><use href="#icon-flag-german"></use></svg>
        <span class="lang-chip__txt">DUB</span>
      </span>
      <span class="lang-chip lang-chip--sub">
        <svg title="Deutsch"><use href="#icon-flag-german"></use></svg>
        <span class="lang-chip__txt">SUB</span>
      </span>
    </td>
  </tr>
</table>
"""

SAMPLE_CATALOG_HTML = """
<div class="seriesListContainer">
  <a href="/anime/rezero-starting-life-in-another-world">Re:ZERO - Starting Life in Another World</a>
  <a href="/anime/naruto">Naruto</a>
  <a href="/anime/naruto/staffel-1">Staffel 1</a>
  <a href="/anime/stream/solo-leveling" data-alternative-title="Ore dake Level Up na Ken">Solo Leveling</a>
  <a href="/anime/naruto">Naruto Duplicate</a>
</div>
"""


class ValidationTests(unittest.TestCase):
    def test_normalize_base_url(self) -> None:
        self.assertEqual(normalize_base_url(None), "https://aniworld.to")
        self.assertEqual(normalize_base_url("   "), "https://aniworld.to")
        self.assertEqual(normalize_base_url("https://aniworld.to/"), "https://aniworld.to")
        self.assertEqual(
            normalize_base_url("http://mirror.example.org:8080/sub/"),
            "http://mirror.example.org:8080/sub",
        )
        for bad in ("ftp://aniworld.to", "javascript:alert(1)", "https://user:pass@aniworld.to", "aniworld.to"):
            with self.assertRaises(ValueError):
                normalize_base_url(bad)

    def test_validate_slug(self) -> None:
        self.assertEqual(validate_slug("attack-on-titan"), "attack-on-titan")
        self.assertEqual(validate_slug("re_zero.2"), "re_zero.2")
        for bad in ("", "..", "stream", "a/b", "slug?x=1", "bad slug"):
            with self.assertRaises(ValueError):
                validate_slug(bad)

    def test_validate_season_key(self) -> None:
        self.assertEqual(validate_season_key("0"), "0")
        self.assertEqual(validate_season_key("1"), "1")
        self.assertEqual(validate_season_key("FILME"), "filme")
        for bad in ("-1", "staffel-1", "abc", "01"):
            with self.assertRaises(ValueError):
                validate_season_key(bad)

    def test_validate_cover_path(self) -> None:
        self.assertEqual(
            validate_cover_path("/media/images/channel/desktop/attack-on-titan-lw0pjwa9?format=jpg"),
            "/media/images/channel/desktop/attack-on-titan-lw0pjwa9?format=jpg",
        )
        self.assertEqual(validate_cover_path("/public/img/cover/aot.jpg"), "/public/img/cover/aot.jpg")
        for bad in (
            "/etc/passwd",
            "/media/images/../secret.jpg",
            "/media/images/test?url=https://evil.test",
            "https://evil.test/public/a.jpg",
            "/public/a\\b.jpg",
            "/public//a.jpg",
            "/public/a@b.jpg",
            "/public/a b.jpg",
        ):
            with self.assertRaises(ValueError):
                validate_cover_path(bad)


class LanguageAndChallengeTests(unittest.TestCase):
    def test_normalize_lang_chip(self) -> None:
        self.assertEqual(normalize_lang_chip(flag_id="#icon-flag-german", mode="DUB")["code"], "ger-dub")
        self.assertEqual(normalize_lang_chip(flag_id="#icon-flag-german", mode="SUB")["code"], "ger-sub")
        self.assertEqual(normalize_lang_chip(flag_id="#icon-flag-english", mode="SUB")["code"], "eng-sub")
        self.assertEqual(normalize_lang_chip(flag_id="#icon-flag-english", mode="DUB")["code"], "eng-dub")
        self.assertEqual(normalize_lang_chip(flag_id="#icon-flag-japanese", mode="DUB")["code"], "jap-dub")

    def test_normalize_language_legacy_variants(self) -> None:
        self.assertEqual(normalize_language(src="/public/img/german.svg")["code"], "ger-dub")
        self.assertEqual(normalize_language(src="/public/img/japanese-german.svg")["code"], "ger-sub")
        self.assertEqual(normalize_language(src="/public/img/japanese-english.svg")["code"], "eng-sub")
        self.assertEqual(normalize_language(src="/public/img/english.svg")["code"], "eng-dub")
        self.assertEqual(normalize_language(src="/public/img/english-german.svg")["code"], "eng-ger-sub")
        self.assertEqual(normalize_language(lang_key="1")["code"], "ger-dub")
        self.assertEqual(normalize_language(lang_key="2")["code"], "eng-sub")
        self.assertEqual(normalize_language(lang_key="3")["code"], "ger-sub")
        self.assertEqual(normalize_language(lang_key="4")["code"], "eng-dub")
        self.assertIsNone(normalize_language())

    def test_detect_challenge(self) -> None:
        self.assertTrue(detect_challenge(403, "<html><title>Just a moment...</title></html>"))
        self.assertTrue(detect_challenge(200, '<div class="g-recaptcha"></div>'))
        self.assertTrue(detect_challenge(503, "DDoS-Guard protection"))
        self.assertFalse(detect_challenge(200, "<html><h1>Attack on Titan</h1></html>"))


class ParserTests(unittest.TestCase):
    def test_parse_suggest_json(self) -> None:
        payload = {
            "counts": {"shows": "2"},
            "shows": [
                {
                    "name": "Re:ZERO - Starting Life in Another World",
                    "url": "/anime/rezero-starting-life-in-another-world",
                    "poster": "rezero-oahb0f2y",
                    "year": 2016,
                },
                {
                    "name": "Duplicate",
                    "url": "/anime/rezero-starting-life-in-another-world",
                    "poster": "rezero-oahb0f2y",
                    "year": 2016,
                },
            ],
        }
        results = parse_suggest_json(payload, "https://aniworld.to")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["slug"], "rezero-starting-life-in-another-world")
        self.assertEqual(results[0]["year"], "2016")
        self.assertEqual(
            results[0]["cover_path"],
            "/media/images/channel/desktop/rezero-oahb0f2y?format=jpg",
        )
        self.assertEqual(
            results[0]["url"],
            "https://aniworld.to/anime/rezero-starting-life-in-another-world",
        )

    def test_parse_search_json_and_catalog_html(self) -> None:
        legacy_payload = [
            {
                "title": "<em>Attack</em> on Titan",
                "description": "<p>Action &amp; Drama</p>",
                "link": "/anime/stream/attack-on-titan/staffel-1",
            },
            {
                "title": "Genre Link",
                "description": "not anime",
                "link": "/genre/action",
            },
        ]
        results = parse_search_json(legacy_payload, "https://aniworld.to")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["slug"], "attack-on-titan")

        search_res = parse_search_html(
            '<a href="/anime/bleach">Bleach</a><a href="/other">Other</a>',
            "https://aniworld.to",
        )
        self.assertEqual(len(search_res), 1)
        self.assertEqual(search_res[0]["slug"], "bleach")

        catalog = parse_catalog_html(SAMPLE_CATALOG_HTML, "https://aniworld.to")
        self.assertEqual(
            [c["slug"] for c in catalog],
            ["rezero-starting-life-in-another-world", "naruto", "solo-leveling"],
        )
        self.assertEqual(catalog[2]["alternative_titles"], ["Ore dake Level Up na Ken"])

    def test_parse_modern_series_html(self) -> None:
        series = parse_series_html(SAMPLE_MODERN_SERIES_HTML, "attack-on-titan", "https://aniworld.to")
        self.assertEqual(series["title"], "Attack on Titan")
        self.assertEqual(series["description"], "Vor mehreren hundert Jahren wurde die Menschheit bedroht.")
        self.assertEqual(
            series["cover_path"],
            "/media/images/channel/desktop/attack-on-titan-lw0pjwa9?format=jpg",
        )
        self.assertEqual(series["years"], "2013 – 2023")
        self.assertEqual(series["genres"], ["Actiondrama", "Action"])
        self.assertEqual(
            series["rating"],
            {"percent": "95 %", "count": "17.380", "label": "95 % (17.380 ratings)"},
        )
        self.assertEqual(series["seasons"], [1, 2])
        self.assertTrue(series["has_movies"])
        self.assertEqual(series["movies_season_key"], "0")
        self.assertEqual(series["initial_season_key"], "1")
        self.assertEqual(series["url"], "https://aniworld.to/anime/attack-on-titan")

        initial = series["initial_season"]
        self.assertEqual(initial["episode_count"], 2)
        self.assertEqual(
            initial["language_counts"],
            {"ger-dub": 1, "ger-sub": 1, "eng-sub": 1, "eng-dub": 1},
        )
        self.assertEqual(initial["episodes"][0]["title_de"], "An dich in 2000 Jahren")
        self.assertEqual(initial["episodes"][0]["title_en"], "To You, in 2000 Years")
        self.assertEqual(initial["episodes"][1]["title_de"], "That Day")
        self.assertEqual(initial["episodes"][1]["title_en"], "")

    def test_parse_legacy_series_html(self) -> None:
        series = parse_series_html(SAMPLE_LEGACY_SERIES_HTML, "legacy-show", "https://aniworld.to")
        self.assertEqual(series["title"], "Legacy Show")
        self.assertEqual(series["alternative_titles"], ["Legacy Alt", "Other Name"])
        self.assertEqual(series["cover_path"], "/public/img/cover/legacy.jpg")
        self.assertEqual(series["movies_season_key"], "filme")
        self.assertEqual(series["url"], "https://aniworld.to/anime/stream/legacy-show")
        self.assertEqual(series["initial_season"]["language_counts"], {"ger-dub": 1, "ger-sub": 1})

    def test_parse_staffel_0_movies(self) -> None:
        series = parse_series_html(SAMPLE_MOVIES_HTML, "solo-movie", "https://aniworld.to")
        self.assertEqual(series["seasons"], [])
        self.assertTrue(series["has_movies"])
        self.assertEqual(series["movies_season_key"], "0")
        self.assertEqual(series["initial_season_key"], "0")

        parsed = parse_episodes_html(SAMPLE_MOVIES_HTML, "solo-movie", "0", "https://aniworld.to")
        self.assertEqual(parsed["label"], "Movies")
        self.assertEqual(parsed["episode_count"], 1)
        self.assertEqual([l["code"] for l in parsed["episodes"][0]["languages"]], ["ger-dub", "ger-sub"])


class ClientMockTests(unittest.TestCase):
    def _make_response(self, status_code: int = 200, text: str = "", json_data=None, content_type: str = "text/html") -> MagicMock:
        resp = MagicMock()
        resp.status_code = status_code
        resp.text = text
        resp.headers = {"Content-Type": content_type}
        resp.content = text.encode("utf-8")
        if json_data is not None:
            resp.json.return_value = json_data
        else:
            resp.json.side_effect = ValueError("not json")
        return resp

    def test_search_suggest_cache_and_refresh(self) -> None:
        session = MagicMock()
        payload = {
            "shows": [
                {"name": "Naruto", "url": "/anime/naruto", "poster": "naruto-123", "year": 2002}
            ]
        }
        session.request.return_value = self._make_response(200, text="{}", json_data=payload)
        client = AniworldClient(session=session)
        first = client.search("Naruto")
        second = client.search("naruto")
        self.assertEqual(first["source"], "suggest")
        self.assertEqual(second["count"], 1)
        self.assertEqual(session.request.call_count, 1)

        client.search("Naruto", refresh=True)
        self.assertEqual(session.request.call_count, 2)

    def test_search_falls_back_to_catalog_and_returns_empty_without_404(self) -> None:
        session = MagicMock()
        session.request.side_effect = [
            self._make_response(404, text="Not Found"),  # /api/search/suggest
            self._make_response(404, text="Not Found"),  # /ajax/search
            self._make_response(200, text=SAMPLE_CATALOG_HTML),  # /animes
        ]
        client = AniworldClient(session=session)
        res = client.search("Re:Zero")
        self.assertEqual(res["source"], "catalog_fallback")
        self.assertEqual(res["results"][0]["slug"], "rezero-starting-life-in-another-world")

        # When catalog has no match, return count 0 cleanly instead of raising 404
        session.request.side_effect = [
            self._make_response(404, text="Not Found"),
            self._make_response(404, text="Not Found"),
        ]
        empty_res = client.search("NothingMatchesThis")
        self.assertEqual(empty_res["count"], 0)
        self.assertEqual(empty_res["results"], [])

    def test_blocked_and_error_mapping(self) -> None:
        session = MagicMock()
        session.request.return_value = self._make_response(403, text="Cloudflare Just a moment...")
        client = AniworldClient(session=session)
        with self.assertRaises(AniworldBlockedError):
            client.get_series("naruto")

        session.request.return_value = self._make_response(404, text="Not Found")
        with self.assertRaises(AniworldNotFoundError):
            client.get_series("missing")

        session.request.side_effect = requests.ConnectionError("DNS failed")
        with self.assertRaises(AniworldNetworkError):
            client.get_series("naruto")

    def test_parse_browse_html_and_get_browse(self) -> None:
        html = """
        <div class="seriesListContainer">
          <div class="series-card">
            <a href="/anime/chainsaw-man">
              <img data-src="/media/images/channel/desktop/chainsaw-man?format=jpg" src="data:image/gif;base64,R0lGOD" alt="Chainsaw Man">
              <h3>Chainsaw Man</h3>
              <span class="episode-badge">12</span>
              <span class="lang-chip lang-chip--dub">
                <svg title="Deutsch"><use href="#icon-flag-german"></use></svg>
                <span class="lang-chip__txt">DUB</span>
              </span>
              <span class="lang-chip lang-chip--sub">
                <svg title="Deutsch"><use href="#icon-flag-german"></use></svg>
                <span class="lang-chip__txt">SUB</span>
              </span>
            </a>
          </div>
          <a href="/anime/other-show/staffel-1/episode-5">Folge 5</a>
          <div class="seriesCoverBox">
            <a href="/anime/stream/legacy-anime" title="Legacy Anime">
              <img src="/public/img/cover/legacy.jpg" alt="Legacy Anime">
              <img class="flag" src="/public/img/japanese-german.svg" title="Mit deutschen Untertiteln">
            </a>
          </div>
          <a href="/anime/chainsaw-man">Chainsaw Man Duplicate</a>
        </div>
        """
        cards = parse_browse_html(html, "https://aniworld.to")
        self.assertEqual(len(cards), 2)
        self.assertEqual(cards[0]["slug"], "chainsaw-man")
        self.assertEqual(cards[0]["title"], "Chainsaw Man")
        self.assertEqual(cards[0]["cover_path"], "/media/images/channel/desktop/chainsaw-man?format=jpg")
        self.assertEqual([l["code"] for l in cards[0]["languages"]], ["ger-dub", "ger-sub"])
        self.assertEqual(cards[1]["slug"], "legacy-anime")
        self.assertEqual(cards[1]["cover_path"], "/public/img/cover/legacy.jpg")
        self.assertEqual([l["code"] for l in cards[1]["languages"]], ["ger-sub"])

        session = MagicMock()
        session.request.return_value = self._make_response(200, text=html)
        client = AniworldClient(session=session)
        first = client.get_browse("popular")
        second = client.get_browse("popular")
        self.assertEqual(first["count"], 2)
        self.assertEqual(second["source"], "/beliebte-animes")
        self.assertEqual(session.request.call_count, 1)

        with self.assertRaises(ValueError):
            client.get_browse("invalid")

        session.request.return_value = self._make_response(403, text="Cloudflare Just a moment...")
        with self.assertRaises(AniworldBlockedError):
            client.get_browse("new", refresh=True)


if __name__ == "__main__":
    unittest.main()
