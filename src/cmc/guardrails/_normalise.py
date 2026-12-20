"""Shared text normalisation for guardrails (private).

Evasion via look-alike characters is cheap, so every guardrail matches on normalised text:
NFKC (full-width letters and digits), hidden characters removed, any Unicode decimal digit
(Devanagari ``३``, Arabic-Indic, ...) mapped to ASCII, and optionally Cyrillic / Greek
homoglyphs mapped to Latin.
"""

from __future__ import annotations

import re
import unicodedata

# Zero-width, bidi-control, word-joiner, BOM, soft hyphen and Unicode "tag" characters.
HIDDEN_RE = re.compile(
    "[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u206a-\u206f\ufeff\U000e0000-\U000e007f]"
)

# Common Cyrillic / Greek letters that render like Latin ones.
HOMOGLYPHS = str.maketrans(
    {
        "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h", "о": "o",
        "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "ѕ": "s", "і": "i", "ї": "i",
        "ј": "j", "ԁ": "d", "ɡ": "g", "ո": "n", "ս": "u",
        "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
        "С": "C", "Т": "T", "Х": "X", "І": "I",
        "α": "a", "β": "b", "ε": "e", "η": "n", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
        "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "γ": "y",
        "Α": "A", "Β": "B", "Ε": "E", "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P",
        "Τ": "T", "Χ": "X",
    }
)  # fmt: skip


def ascii_digits(text: str) -> str:
    """Map every Unicode decimal digit (category Nd) to its ASCII digit."""
    if text.isascii():
        return text
    return "".join(
        str(unicodedata.digit(ch)) if unicodedata.category(ch) == "Nd" else ch for ch in text
    )


def basic(text: str) -> str:
    """NFKC, hidden characters removed, Unicode digits mapped to ASCII. Keeps case."""
    return ascii_digits(HIDDEN_RE.sub("", unicodedata.normalize("NFKC", text)))


def with_homoglyphs(text: str) -> str:
    """:func:`basic` plus Cyrillic/Greek look-alikes mapped to Latin. Keeps case."""
    return basic(text).translate(HOMOGLYPHS)
