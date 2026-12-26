"""Language normalization and track-trait detection helpers."""

from __future__ import annotations

import re

# Canonical codes are ISO 639-2/T (3-letter terminological codes).
# Map ISO 639-1, ISO 639-2/B, common aliases, and English/German names -> ISO 639-2/T.
_LANGUAGE_ALIASES: dict[str, str] = {
    # Undefined / unknown
    "und": "und",
    "unk": "und",
    "unknown": "und",
    "unbekannt": "und",
    "none": "und",
    # Wildcard
    "*": "*",
    "all": "*",
    "any": "*",
    "alle": "*",
    # German
    "de": "deu",
    "deu": "deu",
    "ger": "deu",
    "german": "deu",
    "deutsch": "deu",
    # English
    "en": "eng",
    "eng": "eng",
    "english": "eng",
    "englisch": "eng",
    # Japanese
    "ja": "jpn",
    "jp": "jpn",
    "jpn": "jpn",
    "japanese": "jpn",
    "japanisch": "jpn",
    # French
    "fr": "fra",
    "fra": "fra",
    "fre": "fra",
    "french": "fra",
    "französisch": "fra",
    "franzoesisch": "fra",
    "français": "fra",
    "francais": "fra",
    # Spanish
    "es": "spa",
    "spa": "spa",
    "spanish": "spa",
    "spanisch": "spa",
    "español": "spa",
    "espanol": "spa",
    # Italian
    "it": "ita",
    "ita": "ita",
    "italian": "ita",
    "italienisch": "ita",
    "italiano": "ita",
    # Portuguese
    "pt": "por",
    "por": "por",
    "portuguese": "por",
    "portugiesisch": "por",
    "português": "por",
    "portugues": "por",
    # Russian
    "ru": "rus",
    "rus": "rus",
    "russian": "rus",
    "russisch": "rus",
    # Chinese
    "zh": "zho",
    "zho": "zho",
    "chi": "zho",
    "chinese": "zho",
    "chinesisch": "zho",
    "mandarin": "zho",
    "cantonese": "zho",
    "kantonesisch": "zho",
    # Korean
    "ko": "kor",
    "kor": "kor",
    "korean": "kor",
    "koreanisch": "kor",
    # Dutch
    "nl": "nld",
    "nld": "nld",
    "dut": "nld",
    "dutch": "nld",
    "niederländisch": "nld",
    "niederlaendisch": "nld",
    "holländisch": "nld",
    "hollaendisch": "nld",
    # Polish
    "pl": "pol",
    "pol": "pol",
    "polish": "pol",
    "polnisch": "pol",
    # Turkish
    "tr": "tur",
    "tur": "tur",
    "turkish": "tur",
    "türkisch": "tur",
    "tuerkisch": "tur",
    # Czech
    "cs": "ces",
    "ces": "ces",
    "cze": "ces",
    "czech": "ces",
    "tschechisch": "ces",
    # Swedish
    "sv": "swe",
    "swe": "swe",
    "swedish": "swe",
    "schwedisch": "swe",
    # Norwegian
    "no": "nor",
    "nb": "nor",
    "nn": "nor",
    "nor": "nor",
    "nob": "nor",
    "nno": "nor",
    "norwegian": "nor",
    "norwegisch": "nor",
    # Danish
    "da": "dan",
    "dan": "dan",
    "danish": "dan",
    "dänisch": "dan",
    "daenisch": "dan",
    # Finnish
    "fi": "fin",
    "fin": "fin",
    "finnish": "fin",
    "finnisch": "fin",
    # Hungarian
    "hu": "hun",
    "hun": "hun",
    "hungarian": "hun",
    "ungarisch": "hun",
    # Arabic
    "ar": "ara",
    "ara": "ara",
    "arabic": "ara",
    "arabisch": "ara",
    # Hindi
    "hi": "hin",
    "hin": "hin",
    "hindi": "hin",
    # Ukrainian
    "uk": "ukr",
    "ukr": "ukr",
    "ukrainian": "ukr",
    "ukrainisch": "ukr",
    # Greek
    "el": "ell",
    "ell": "ell",
    "gre": "ell",
    "greek": "ell",
    "griechisch": "ell",
    # Hebrew
    "he": "heb",
    "heb": "heb",
    "hebrew": "heb",
    "hebräisch": "heb",
    "hebraeisch": "heb",
    # Romanian
    "ro": "ron",
    "ron": "ron",
    "rum": "ron",
    "romanian": "ron",
    "rumänisch": "ron",
    "rumaenisch": "ron",
    # Bulgarian
    "bg": "bul",
    "bul": "bul",
    "bulgarian": "bul",
    "bulgarisch": "bul",
    # Croatian
    "hr": "hrv",
    "hrv": "hrv",
    "croatian": "hrv",
    "kroatisch": "hrv",
    # Slovak
    "sk": "slk",
    "slk": "slk",
    "slo": "slk",
    "slovak": "slk",
    "slowakisch": "slk",
    # Slovenian
    "sl": "slv",
    "slv": "slv",
    "slovenian": "slv",
    "slowenisch": "slv",
    # Thai
    "th": "tha",
    "tha": "tha",
    "thai": "tha",
    "thailändisch": "tha",
    "thailaendisch": "tha",
    # Vietnamese
    "vi": "vie",
    "vie": "vie",
    "vietnamese": "vie",
    "vietnamesisch": "vie",
    # Indonesian
    "id": "ind",
    "ind": "ind",
    "indonesian": "ind",
    "indonesisch": "ind",
}

# Language names/tokens safe for word-boundary title inference (excludes short
# 2-letter codes and ambiguous words like "no", "id", "hi", "it", "all").
_TITLE_LANGUAGE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(deutsch|german|ger|deu)"
            r"(?![a-zäöüß])"
        ),
        "deu",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(english|englisch|eng)"
            r"(?![a-zäöüß])"
        ),
        "eng",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(japanese|japanisch|jpn)"
            r"(?![a-zäöüß])"
        ),
        "jpn",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(french|französisch|franzoesisch|français|francais|fra|fre)"
            r"(?![a-zäöüß])"
        ),
        "fra",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(spanish|spanisch|español|espanol|spa)"
            r"(?![a-zäöüß])"
        ),
        "spa",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(italian|italienisch|italiano|ita)"
            r"(?![a-zäöüß])"
        ),
        "ita",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(portuguese|portugiesisch|português|portugues|por)"
            r"(?![a-zäöüß])"
        ),
        "por",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(russian|russisch|rus)"
            r"(?![a-zäöüß])"
        ),
        "rus",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(chinese|chinesisch|mandarin|cantonese|kantonesisch|zho|chi)"
            r"(?![a-zäöüß])"
        ),
        "zho",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(korean|koreanisch|kor)"
            r"(?![a-zäöüß])"
        ),
        "kor",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(dutch|niederländisch|niederlaendisch|holländisch|hollaendisch|nld|dut)"
            r"(?![a-zäöüß])"
        ),
        "nld",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(polish|polnisch|pol)"
            r"(?![a-zäöüß])"
        ),
        "pol",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(turkish|türkisch|tuerkisch|tur)"
            r"(?![a-zäöüß])"
        ),
        "tur",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(czech|tschechisch|ces|cze)"
            r"(?![a-zäöüß])"
        ),
        "ces",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(swedish|schwedisch|swe)"
            r"(?![a-zäöüß])"
        ),
        "swe",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(norwegian|norwegisch|nor)"
            r"(?![a-zäöüß])"
        ),
        "nor",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(danish|dänisch|daenisch|dan)"
            r"(?![a-zäöüß])"
        ),
        "dan",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(finnish|finnisch|fin)"
            r"(?![a-zäöüß])"
        ),
        "fin",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(hungarian|ungarisch|hun)"
            r"(?![a-zäöüß])"
        ),
        "hun",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(arabic|arabisch|ara)"
            r"(?![a-zäöüß])"
        ),
        "ara",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(hindi|hin)"
            r"(?![a-zäöüß])"
        ),
        "hin",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(ukrainian|ukrainisch|ukr)"
            r"(?![a-zäöüß])"
        ),
        "ukr",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(greek|griechisch|ell|gre)"
            r"(?![a-zäöüß])"
        ),
        "ell",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(hebrew|hebräisch|hebraeisch|heb)"
            r"(?![a-zäöüß])"
        ),
        "heb",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(romanian|rumänisch|rumaenisch|ron|rum)"
            r"(?![a-zäöüß])"
        ),
        "ron",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(bulgarian|bulgarisch|bul)"
            r"(?![a-zäöüß])"
        ),
        "bul",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(croatian|kroatisch|hrv)"
            r"(?![a-zäöüß])"
        ),
        "hrv",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(slovak|slowakisch|slk)"
            r"(?![a-zäöüß])"
        ),
        "slk",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(slovenian|slowenisch|slv)"
            r"(?![a-zäöüß])"
        ),
        "slv",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(thai|thailändisch|thailaendisch|tha)"
            r"(?![a-zäöüß])"
        ),
        "tha",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(vietnamese|vietnamesisch|vie)"
            r"(?![a-zäöüß])"
        ),
        "vie",
    ),
    (
        re.compile(
            r"(?i)(?<![a-zäöüß])"
            r"(indonesian|indonesisch|ind)"
            r"(?![a-zäöüß])"
        ),
        "ind",
    ),
]

_FORCED_RE = re.compile(
    r"(?i)(?<![a-zäöüß])"
    r"(forced|erzwungen|signs?\s*(?:&|and|und)\s*songs?)"
    r"(?![a-zäöüß])"
)
_SDH_RE = re.compile(
    r"(?i)(?<![a-zäöüß])"
    r"(sdh|cc|h[öo]rgesch[äa]digte[nr]?|hearing[\s_-]*impaired|closed[\s_-]*captions?)"
    r"(?![a-zäöüß])"
)
_COMMENTARY_RE = re.compile(
    r"(?i)(?<![a-zäöüß])"
    r"(commentary|kommentar|audiokommentar|director'?s?\s+commentary|regiekommentar|regie|trivia)"
    r"(?![a-zäöüß])"
)
_VISUAL_IMPAIRED_RE = re.compile(
    r"(?i)(?<![a-zäöüß])"
    r"(audiodeskription|audio[\s_-]*description|h[öo]rfilm|visual(?:ly)?[\s_-]*impaired)"
    r"(?![a-zäöüß])"
)


def normalize_language(code: str | None) -> str:
    """Normalize a language tag or name to canonical ISO 639-2/T.

    Handles ISO 639-1 ("de"), ISO 639-2/B ("ger"), ISO 639-2/T ("deu"),
    BCP 47 tags ("de-DE", "en-US", "zh-Hans"), and common English/German names.
    Returns "und" for unknown/empty values and "*" for wildcard values.
    """
    if not code:
        return "und"
    cleaned = code.strip().lower().replace("_", "-")
    if not cleaned:
        return "und"
    if cleaned in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[cleaned]

    # Try BCP 47 primary subtag (e.g. "de-DE" -> "de", "zh-Hans" -> "zh").
    if "-" in cleaned:
        primary = cleaned.split("-", 1)[0]
        if primary in _LANGUAGE_ALIASES:
            return _LANGUAGE_ALIASES[primary]
        cleaned = primary

    # Accept 3-letter ASCII ISO 639-2 codes we don't have an explicit alias for.
    if len(cleaned) == 3 and cleaned.isascii() and cleaned.isalpha():
        return cleaned

    return "und"


def infer_language_from_title(title: str | None) -> str | None:
    """Infer a canonical ISO 639-2/T language code from a track title."""
    if not title:
        return None
    for pattern, iso_code in _TITLE_LANGUAGE_PATTERNS:
        if pattern.search(title):
            return iso_code
    return None


def detect_track_traits(
    title: str | None,
    *,
    flag_forced: bool = False,
    flag_commentary: bool = False,
    flag_hearing_impaired: bool = False,
    flag_visual_impaired: bool = False,
) -> tuple[bool, bool, bool, bool]:
    """Return (forced, commentary, hearing_impaired, visual_impaired) flags.

    Combines container metadata flags with case-insensitive keyword checks on
    the track title (English and German keywords).
    """
    text = title or ""
    forced = bool(flag_forced or _FORCED_RE.search(text))
    commentary = bool(flag_commentary or _COMMENTARY_RE.search(text))
    hearing_impaired = bool(flag_hearing_impaired or _SDH_RE.search(text))
    visual_impaired = bool(flag_visual_impaired or _VISUAL_IMPAIRED_RE.search(text))
    return forced, commentary, hearing_impaired, visual_impaired
