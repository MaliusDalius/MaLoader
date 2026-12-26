"""Tests for central i18n module, locale parity, AppError, and /api/i18n."""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import i18n
from i18n import AppError, AppValueError, get_catalog, load_locale, normalize_lang, t
from tools.ui import create_app

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


class I18nCoreTests(unittest.TestCase):
    def test_locale_files_have_identical_keys_and_placeholders(self) -> None:
        en_path = PROJECT_ROOT / "locales" / "en.json"
        de_path = PROJECT_ROOT / "locales" / "de.json"
        en_data = json.loads(en_path.read_text(encoding="utf-8"))
        de_data = json.loads(de_path.read_text(encoding="utf-8"))

        self.assertEqual(set(en_data.keys()), set(de_data.keys()))
        for key in en_data:
            en_ph = set(_PLACEHOLDER_RE.findall(en_data[key]))
            de_ph = set(_PLACEHOLDER_RE.findall(de_data[key]))
            self.assertEqual(en_ph, de_ph, f"Placeholder mismatch for key '{key}': {en_ph} vs {de_ph}")

    def test_normalize_lang_and_fallback(self) -> None:
        self.assertEqual(normalize_lang(None), "en")
        self.assertEqual(normalize_lang(""), "en")
        self.assertEqual(normalize_lang("en-US"), "en")
        self.assertEqual(normalize_lang("de-DE"), "de")
        self.assertEqual(normalize_lang("DE_at"), "de")
        self.assertEqual(normalize_lang("fr-FR"), "en")

        self.assertEqual(t("nav.queue"), "Queue")
        self.assertEqual(t("nav.queue", lang="de"), "Warteschlange")
        self.assertEqual(t("catalog.results_heading", lang="en", query="Naruto"), "Search results for “Naruto”")
        self.assertEqual(t("catalog.results_heading", lang="de", query="Naruto"), "Suchergebnisse für „Naruto“")
        self.assertEqual(t("missing.key.xyz", lang="de"), "missing.key.xyz")

        # Simulate a key missing in German -> must fall back to English
        def fake_load(code: str) -> dict[str, str]:
            if code == "en":
                return {"only.en": "English text {name}"}
            return {}

        with mock.patch.object(i18n, "load_locale", side_effect=fake_load):
            self.assertEqual(t("only.en", lang="de", name="World"), "English text World")
            self.assertEqual(get_catalog("de")["only.en"], "English text {name}")

    def test_app_error_keeps_english_message_and_localizes_for_ui(self) -> None:
        err = AppValueError(
            "errors.merger.input_not_found",
            "Input file not found: foo.mkv",
            {"path": "foo.mkv"},
        )
        self.assertIsInstance(err, ValueError)
        self.assertIsInstance(err, AppError)
        self.assertEqual(str(err), "Input file not found: foo.mkv")
        self.assertEqual(err.localize("en"), "Input file not found: foo.mkv")
        self.assertEqual(err.localize("de"), "Eingabedatei nicht gefunden: foo.mkv")


class I18nApiTests(unittest.TestCase):
    def test_api_i18n_endpoint_and_app_error_headers(self) -> None:
        def failing_merge(_job: dict) -> dict:
            raise AppError(
                "errors.merger.input_not_found",
                "Input file not found: test.mkv",
                {"path": "test.mkv"},
                http_status=400,
                error_type="invalid_request",
            )

        app = create_app(client=mock.MagicMock(default_base_url="https://aniworld.to"), on_merge=failing_merge)
        client = app.test_client()

        en_res = client.get("/api/i18n?lang=en")
        self.assertEqual(en_res.status_code, 200)
        en_body = en_res.get_json()
        self.assertEqual(en_body["lang"], "en")
        self.assertEqual(en_body["default_lang"], "en")
        self.assertEqual(en_body["supported_langs"], ["en", "de"])
        self.assertEqual(en_body["messages"]["nav.queue"], "Queue")

        de_res = client.get("/api/i18n?lang=de")
        self.assertEqual(de_res.status_code, 200)
        de_body = de_res.get_json()
        self.assertEqual(de_body["lang"], "de")
        self.assertEqual(de_body["messages"]["nav.queue"], "Warteschlange")
        self.assertEqual(set(en_body["messages"].keys()), set(de_body["messages"].keys()))

        # AppError localized via X-Lang header
        err_en = client.post(
            "/api/merge",
            headers={"X-Lang": "en"},
            json={"output_path": "out.mkv", "inputs": [{"path": "test.mkv"}]},
        )
        self.assertEqual(err_en.status_code, 400)
        eb = err_en.get_json()
        self.assertEqual(eb["error_code"], "errors.merger.input_not_found")
        self.assertEqual(eb["error_params"], {"path": "test.mkv"})
        self.assertEqual(eb["error"], "Input file not found: test.mkv")

        err_de = client.post(
            "/api/merge",
            headers={"X-Lang": "de"},
            json={"output_path": "out.mkv", "inputs": [{"path": "test.mkv"}]},
        )
        self.assertEqual(err_de.status_code, 400)
        db = err_de.get_json()
        self.assertEqual(db["error_code"], "errors.merger.input_not_found")
        self.assertEqual(db["error"], "Eingabedatei nicht gefunden: test.mkv")

        # Sanity: load_locale returns full dict
        self.assertGreater(len(load_locale("en")), 100)


if __name__ == "__main__":
    unittest.main()
