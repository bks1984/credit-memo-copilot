"""PII redaction (OWASP LLM02 sensitive information disclosure; DPDP data minimisation).

:func:`redact` masks Indian identifiers before any text is sent to an LLM and before it is
written to logs. Fictional ``ZZFAK`` PANs and already-masked Aadhaar numbers are masked too,
so the same code path is exercised on synthetic data as on real data.

The text is normalised first (NFKC, hidden characters removed, Devanagari / full-width and
other Unicode digits mapped to ASCII) and the *normalised* text is returned with
``[LABEL]`` tokens, so offsets refer to the normalised string.

Order matters: specific patterns (email, PAN, Aadhaar, IFSC, mobile) run before the broad
account-number pattern so each value is counted once under its own label. When in doubt the
redactor over-masks: a 12-digit UPI reference starting 2-9 is masked as ``[AADHAAR]``.
Every pattern is bounded, so redaction is linear-time on adversarial input.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from cmc.guardrails._normalise import basic

_B = r"(?<![A-Za-z0-9])"  # left boundary: not inside a word / identifier
_E = r"(?![A-Za-z0-9])"  # right boundary
_NB = _B + r"(?<![0-9][.,])"  # numbers: also not the tail of a grouped / decimal number
_NE = _E + r"(?![.,][0-9])"  # numbers: also not followed by a decimal / grouped part

# (label, regex). Labels are also the replacement tokens: "[PAN]", "[AADHAAR]", ...
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "EMAIL",
        re.compile(
            r"(?<![\w.+-])[\w.+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}" + _E
        ),
    ),
    # Any 5 letters + 4 digits + letter, optional single space/hyphen separators, any case.
    ("PAN", re.compile(_B + r"[A-Za-z]{5}[ -]?[0-9]{4}[ -]?[A-Za-z]" + _E)),
    (
        "AADHAAR",
        re.compile(
            _NB + r"(?<!\+)(?:[2-9][0-9]{3}([ .-]?)[0-9]{4}\1[0-9]{4}"
            r"|[Xx*]{4}[ .-][Xx*]{4}[ .-][0-9]{4})" + _NE
        ),
    ),
    ("IFSC", re.compile(_B + r"[A-Za-z]{4}0[A-Za-z0-9]{6}" + _E)),
    (
        "PHONE",
        # Optional +91 / 91 / 0 prefix, then 10 digits starting 6-9 with any single
        # space/hyphen separators ("98765 43210", "98-765-43210", "9876-543-210").
        re.compile(
            r"(?<![A-Za-z0-9+])(?<![0-9][.,])(?:\+91[ -]?|\(\+91\)[ -]?|91[ -]|0)?"
            r"[6-9](?:[ -]?[0-9]){9}" + _NE
        ),
    ),
    (
        "ACCOUNT",
        re.compile(
            _NB
            + r"(?:[0-9]{9,18}|(?:[0-9]{4}[ -]){2,4}[0-9]{1,4})"
            + _NE
            + r"|"
            + _B
            + r"[Xx*]{4,}[0-9]{3,6}"
            + _E
        ),
    ),
)


@dataclass(frozen=True)
class RedactionResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def redact(text: str) -> RedactionResult:
    """Return normalised ``text`` with identifiers replaced by ``[LABEL]`` tokens plus
    per-label counts."""
    text = basic(text)
    counts: dict[str, int] = {}
    for label, rx in _RULES:
        text, n = rx.subn(f"[{label}]", text)
        if n:
            counts[label] = n
    return RedactionResult(text, counts)


def redact_text(text: str) -> str:
    """Convenience wrapper returning only the redacted string (for log formatters)."""
    return redact(text).text


__all__ = ["RedactionResult", "redact", "redact_text"]
