"""Tests for language normalization and track-trait detection."""

from __future__ import annotations

import unittest

from mkv_merger.languages import (
    detect_track_traits,
    infer_language_from_title,
    normalize_language,
)


class TestLanguages(unittest.TestCase):
    def test_normalize_iso_variants(self) -> None:
        self.assertEqual(normalize_language("de"), "deu")
        self.assertEqual(normalize_language("ger"), "deu")
        self.assertEqual(normalize_language("deu"), "deu")
        self.assertEqual(normalize_language("de-DE"), "deu")
        self.assertEqual(normalize_language("Deutsch"), "deu")
        self.assertEqual(normalize_language("German"), "deu")

        self.assertEqual(normalize_language("en"), "eng")
        self.assertEqual(normalize_language("en_US"), "eng")
        self.assertEqual(normalize_language("Englisch"), "eng")

        self.assertEqual(normalize_language("fre"), "fra")
        self.assertEqual(normalize_language("französisch"), "fra")
        self.assertEqual(normalize_language("dut"), "nld")
        self.assertEqual(normalize_language("chi"), "zho")
        self.assertEqual(normalize_language("zh-Hans"), "zho")
        self.assertEqual(normalize_language("cze"), "ces")
        self.assertEqual(normalize_language("gre"), "ell")
        self.assertEqual(normalize_language("rum"), "ron")

    def test_normalize_unknown_and_wildcard(self) -> None:
        self.assertEqual(normalize_language(None), "und")
        self.assertEqual(normalize_language(""), "und")
        self.assertEqual(normalize_language("   "), "und")
        self.assertEqual(normalize_language("*"), "*")
        self.assertEqual(normalize_language("all"), "*")
        self.assertEqual(normalize_language("alle"), "*")
        self.assertEqual(normalize_language("xyz"), "xyz")

    def test_infer_language_from_title(self) -> None:
        self.assertEqual(infer_language_from_title("Deutsch AC3 5.1"), "deu")
        self.assertEqual(infer_language_from_title("German Forced"), "deu")
        self.assertEqual(infer_language_from_title("English DTS-HD MA"), "eng")
        self.assertEqual(infer_language_from_title("Japanisch (Original)"), "jpn")
        self.assertEqual(infer_language_from_title("Français 2.0"), "fra")
        # Avoid false positives on short tokens
        self.assertIsNone(infer_language_from_title("Track 1"))
        self.assertIsNone(infer_language_from_title("No commentary"))
        self.assertIsNone(infer_language_from_title("Full HD"))
        self.assertIsNone(infer_language_from_title(None))

    def test_detect_track_traits(self) -> None:
        self.assertEqual(detect_track_traits("German Forced"), (True, False, False, False))
        self.assertEqual(detect_track_traits("Deutsch Erzwungen"), (True, False, False, False))
        self.assertEqual(detect_track_traits("Signs & Songs"), (True, False, False, False))
        self.assertEqual(detect_track_traits("English SDH"), (False, False, True, False))
        self.assertEqual(detect_track_traits("Deutsch für Hörgeschädigte"), (False, False, True, False))
        self.assertEqual(detect_track_traits("Director's Commentary"), (False, True, False, False))
        self.assertEqual(detect_track_traits("Regiekommentar"), (False, True, False, False))
        self.assertEqual(detect_track_traits("Audiodeskription"), (False, False, False, True))
        self.assertEqual(
            detect_track_traits("Plain", flag_forced=True, flag_hearing_impaired=True),
            (True, False, True, False),
        )


if __name__ == "__main__":
    unittest.main()
