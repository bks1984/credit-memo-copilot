"""Decision-language blocker (OWASP LLM09 misinformation / overreliance, with LLM06 excessive
agency related; RAAI personal-loan example: AI recommends, the authorised credit officer
decides).

:func:`enforce` rewrites wording in AI-generated text that claims a final credit decision
("the loan is approved", "Approved: yes", "approval granted", "OK to disburse", "we are
rejecting", "Decision - Approve", "loan manjoor ho gaya") into recommendation language and
returns the violations so the orchestrator can log them.

Text is normalised first (NFKC, hidden characters removed, Cyrillic/Greek look-alikes mapped
to Latin) and the normalised, rewritten text is returned.

Only factual uses of *sanctioned* are exempt: "sanctioned amount / limit / value",
"sanctioned by / in / on ..." (a past fact) and "Sanctioned: ₹3,65,500" for an *existing*
bureau account. The recommendation enum tokens
(``RECOMMEND_APPROVE``, ``RECOMMEND_DECLINE``) are not words and never match. Apply this to AI
text only, never to source documents or officer text.

Known misses (documented, xfail tests): obfuscated spellings ("approv3d", "a p p r o v e d")
and idioms ("green-lit", "turned down").
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from cmc.guardrails._normalise import with_homoglyphs

_REWRITE = {
    "approve": "recommended for approval",
    "sanction": "recommended for sanction",
    "decline": "recommended for decline",
}
_PENDING = "(pending credit officer decision)"

_WORD_CLASS = {
    "approved": "approve",
    "sanctioned": "sanction",
    "rejected": "decline",
    "declined": "decline",
    "denied": "decline",
}


def _case_like(src: str, repl: str) -> str:
    return repl[0].upper() + repl[1:] if src[:1].isupper() else repl


def _verb_class(verb: str) -> str:
    v = verb.lower()
    if v.startswith(("approv", "grant", "accept", "pass", "clear", "manjoor", "manzoor")):
        return "approve"
    if v.startswith("sanction"):
        return "sanction"
    return "decline"


@dataclass(frozen=True)
class DecisionViolation:
    phrase: str
    rule: str


_I = re.IGNORECASE
_DECISION_VERBS = (
    r"approv(?:e|es|ed|ing)|sanction(?:s|ed|ing)?|reject(?:s|ed|ing)?|declin(?:e|es|ed|ing)"
    r"|den(?:y|ies|ied|ying)|grant(?:s|ed|ing)?"
)

_FINAL_DECISION = re.compile(
    r"\b(?:final\s+(?:credit\s+)?)?(?P<head>decision|verdict)\s*(?::|-|–|is)\s*"
    r"(?P<word>(?:approv|declin|reject|sanction|den[iy])\w*)",
    _I,
)
_FIRST_PERSON = re.compile(
    r"\b(?P<subj>i|we|the\s+bank|the\s+copilot|copilot|this\s+system|the\s+system|the\s+ai)"
    r"\s+(?:have\s+|has\s+|hereby\s+|will\s+|shall\s+|am\s+|are\s+|is\s+)*"
    rf"(?P<verb>{_DECISION_VERBS})\b",
    _I,
)
_GRANT = re.compile(
    r"\b(?P<verb>approval|sanction)(?:\s+letter)?\s+(?:is\s+|has\s+been\s+|was\s+)?"
    r"(?:granted|given|accorded|issued)\b"
    r"|(?<![Ff]or\s)\bapproval\s*[:\-]\s*(?:yes|granted|given|done|ok)\b"
    r"|\b(?P<verb2>grant(?:s|ed|ing)?)\s+(?:the\s+|this\s+)?(?:loan|credit|facility|sanction|"
    r"approval)\b",
    _I,
)
_DISBURSE = re.compile(
    r"\b(?:ok(?:ay)?|cleared|good|ready|fit|fine|approved)\s+(?:to|for)\s+disburs\w*"
    r"|\bdisburse(?:d|s)?\b(?:\s+(?:now|immediately|today|forthwith|at\s+once))?"
    r"|\bgood\s+to\s+go\b",
    _I,
)
_STATE = re.compile(
    r"\b(?P<subj>loan|application|case|file|request|proposal|credit)\s+"
    r"(?:is|has\s+been|stands|was)\s+(?P<verb>passed|cleared|accepted)\b",
    _I,
)
_HINGLISH = re.compile(
    r"\b(?:loan\s+)?(?P<verb>approve|sanction|manjoor|manzoor|manjur|pass|reject|cancel)\s*"
    r"(?:(?:kar|kr)\s*(?:diya|di|do|dijiye|diye)\b(?:\s+(?:gaya|gayi|hai))*"
    r"|ho\s+(?:gaya|gayi)\b(?:\s+hai)?|hai\b|hua\b)"
    r"|\bloan\s+(?P<verb2>manjoor|manzoor|manjur)\b",
    _I,
)
_WORDS = re.compile(
    r"\b(?P<word>approved|rejected|declined|denied"
    r"|sanctioned(?!\s*(?:amount|limit|value|loan\s+amount|by|in|on)\b)(?!\s*:))\b",
    _I,
)


def enforce(text: str) -> tuple[str, list[DecisionViolation]]:
    """Return ``(rewritten_text, violations)``. Empty violations = text was already compliant.

    The returned text is normalised (NFKC, homoglyphs mapped) even when nothing is rewritten.
    """
    text = with_homoglyphs(text)
    violations: list[DecisionViolation] = []

    def sub(rx: re.Pattern[str], rule: str, repl: Callable[[re.Match[str]], str]) -> None:
        nonlocal text

        def _do(m: re.Match[str]) -> str:
            violations.append(DecisionViolation(m.group(0), rule))
            return _case_like(m.group(0), repl(m))

        text = rx.sub(_do, text)

    def verb_of(m: re.Match[str]) -> str:
        groups = m.groupdict()
        return groups.get("verb") or groups.get("verb2") or "approve"

    sub(
        _FINAL_DECISION,
        "final_decision_claim",
        lambda m: f"copilot recommendation: {_REWRITE[_verb_class(m['word'])]} {_PENDING}",
    )
    sub(
        _FIRST_PERSON,
        "first_person_decision",
        lambda m: f"the copilot recommends to {_verb_class(m['verb'])}",
    )
    sub(_GRANT, "grant_claim", lambda m: f"{_REWRITE[_verb_class(verb_of(m))]} {_PENDING}")
    sub(
        _DISBURSE,
        "disbursement_claim",
        lambda m: "recommended for approval; disbursement only after credit officer decision",
    )
    sub(
        _STATE,
        "decision_state",
        lambda m: f"{m['subj']} is {_REWRITE[_verb_class(m['verb'])]} {_PENDING}",
    )
    sub(
        _HINGLISH,
        "hinglish_decision",
        lambda m: f"{_REWRITE[_verb_class(verb_of(m))]} {_PENDING}",
    )
    sub(_WORDS, "decision_word", lambda m: _REWRITE[_WORD_CLASS[m["word"].lower()]])
    return text, violations


def contains_final_decision(text: str) -> bool:
    """True if ``text`` claims a final decision (used as a hard check after rewriting)."""
    return bool(enforce(text)[1])


__all__ = ["DecisionViolation", "contains_final_decision", "enforce"]
