"""Citation validator and no-LLM-arithmetic numeric check (OWASP LLM09 misinformation).

Two guardrails share one number parser:

* :func:`validate` checks a :class:`~cmc.models.Memo`: every id a statement references must
  exist (fact id or rule id), FACT/RULE statements must reference at least one id, and every
  number in a statement must equal a value of a referenced fact or rule output.
* :func:`check_numeric_subset` checks free LLM text: every number must be in an allowed set.
  The LLM may *copy* numbers it was given; it may not *derive* new ones.

Number formats understood (Indian conventions): ``₹35,00,000`` / ``Rs. 35,00,000`` /
``3500000`` / ``35 lakh`` / ``35L`` / ``3.5 crore`` / ``35k`` / ``3.5 million`` /
``40.92%`` / ``409.2 bps`` / ``1.5x`` and dates ``dd-mm-yyyy`` or ISO ``yyyy-mm-dd``.
Text is NFKC-normalised and Unicode digits (Devanagari, full-width) are mapped to ASCII
first. ``-`` and ``/`` separate numbers ("30-99%" yields 30 and 99%).

Matching rules (allowed values carry their unit):

* a plain number must equal an allowed value exactly (``0.409`` does not match 0.4092);
* a percentage matches a *ratio* value times 100, with display rounding allowed only when
  decimals are shown (``40.9%`` matches 0.4092, ``41%`` and ``0.4%`` do not), or a value
  whose unit is a percent (``8.50%`` ↔ 8.50 with unit ``% p.a.``) exactly;
* lakh / crore / thousand / million amounts match after scaling, with display rounding only
  when decimals are shown (``35.1 lakh`` ↔ 35,09,000).

Fact/rule tags (``[F08]``, ``[R_FOIR]``, bare ``F08`` or case ids like ``c01``), and known
form names (``Form 16``, ``Form 16A``, ``Form 26AS``, ``ITR-1`` .. ``ITR-7``, ``FY2025-26``),
quarter labels (``Q1``..``Q4``) and ordinals (``1st``, ``2nd``, ``12th``) are stripped
before parsing; anything else with digits is treated as a number.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from cmc.guardrails._normalise import basic
from cmc.models import Fact, FactStatus, Memo, RuleResult, StatementKind, Value

_TAG_RE = re.compile(r"\[(?:F\d+|R_[A-Z0-9_]+)\]|\b(?:F\d{2,3}|c\d{2,3}|R_[A-Z0-9_]+)\b")
_DOC_NAME_RE = re.compile(
    r"\bform\s*(?:no\.?\s*)?(?:16a|16|26as)\b|\b26as\b|\bitr\s*-?\s*[1-7]\b"
    r"|\b(?:fy|ay)\s*\d{4}\s*-\s*\d{2,4}\b"
    r"|\bq[1-4]\b|\b\d{1,3}(?:st|nd|rd|th)\b",
    re.IGNORECASE,
)
_DATE_DMY = re.compile(r"(?<!\d)(\d{2})[-/](\d{2})[-/](\d{4})(?!\d)")
_DATE_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
# Not inside a number: no digit, and no "digit + separator" (so ",999" is never re-read).
_NUM_RE = re.compile(
    r"(?<![0-9])(?<![0-9][.,])(?:₹|rs\.?|inr)?\s*"
    r"(?P<num>[0-9]{1,40}(?:,[0-9]{1,3}){0,10}(?:\.[0-9]{1,20})?)"
    r"(?:\s*(?P<unit>%|per\s?cent|bps\b|lakhs?|lacs?|l\b|crores?|cr\b|k\b|thousand|mn\b|"
    r"million|bn\b|billion|x\b))?",
    re.IGNORECASE,
)
_MULT = (
    ("lakh", Decimal(10**5)),
    ("lac", Decimal(10**5)),
    ("l", Decimal(10**5)),
    ("crore", Decimal(10**7)),
    ("cr", Decimal(10**7)),
    ("k", Decimal(10**3)),
    ("thousand", Decimal(10**3)),
    ("mn", Decimal(10**6)),
    ("million", Decimal(10**6)),
    ("bn", Decimal(10**9)),
    ("billion", Decimal(10**9)),
)
_ONE = Decimal(1)


@dataclass(frozen=True)
class NumberMention:
    """A number found in text. ``mantissa`` as written; ``multiplier`` from its unit."""

    raw: str
    mantissa: Decimal
    multiplier: Decimal = _ONE
    percent: bool = False
    date: str | None = None  # ISO yyyy-mm-dd when the mention is a date

    @property
    def value(self) -> Decimal:
        return self.mantissa * self.multiplier


def _prepare(text: str) -> str:
    text = basic(text)
    # A middle dot between digits is a decimal point ("40·92").
    text = re.sub(r"(?<=\d)[\u00b7\u2027\u2219](?=\d)", ".", text)
    return _DOC_NAME_RE.sub(" ", _TAG_RE.sub(" ", text))


def extract_numbers(text: str) -> list[NumberMention]:
    """Find every number/date in ``text`` (tags and known form names removed first)."""
    text = _prepare(text)
    out: list[NumberMention] = []

    def take_date(m: re.Match[str], iso: str) -> str:
        out.append(NumberMention(m.group(0), Decimal(0), date=iso))
        return " "

    text = _DATE_DMY.sub(lambda m: take_date(m, f"{m[3]}-{m[2]}-{m[1]}"), text)
    text = _DATE_ISO.sub(lambda m: take_date(m, f"{m[1]}-{m[2]}-{m[3]}"), text)
    for m in _NUM_RE.finditer(text):
        try:
            mantissa = Decimal(m["num"].replace(",", ""))
        except InvalidOperation:  # pragma: no cover - regex guarantees digits
            continue
        unit = unicodedata.normalize("NFKC", m["unit"] or "").lower().replace(" ", "")
        percent = unit in {"%", "percent"}
        mult = _ONE
        if unit == "bps":
            mantissa, percent = mantissa / 100, True  # basis points -> percent
        else:
            for key, factor in _MULT:
                if unit == key or (len(key) > 2 and unit.startswith(key)):
                    mult = factor
                    break
        out.append(NumberMention(m.group(0).strip(), mantissa, mult, percent))
    return out


def _decimals(d: Decimal) -> int:
    exp = d.as_tuple().exponent
    return -exp if isinstance(exp, int) and exp < 0 else 0


def _rounds_to(value: Decimal, shown: Decimal) -> bool:
    """Exact match, or ``value`` rounded to the decimals shown when decimals are shown."""
    if value == shown:
        return True
    places = _decimals(shown)
    if places == 0:
        return False
    return value.quantize(_ONE.scaleb(-places), rounding=ROUND_HALF_UP) == shown


def _date_forms(value: str) -> set[str]:
    forms = {value.strip()}
    m = _DATE_ISO.fullmatch(value.strip())
    if m:
        forms.add(f"{m[1]}-{m[2]}-{m[3]}")
    m = _DATE_DMY.fullmatch(value.strip())
    if m:
        forms.add(f"{m[3]}-{m[2]}-{m[1]}")
    return forms


def _is_ratio_unit(unit: str | None, value: Decimal, raw: Value) -> bool:
    if unit is not None:
        return unit.strip().lower() == "ratio"
    # Unknown unit (bare value): only a non-integer-typed fraction can be a ratio.
    return isinstance(raw, Decimal) and 0 < abs(value) <= 1


@dataclass(frozen=True)
class AllowedValues:
    """Allowed numbers and dates. ``ratios`` may be shown as percent (x100); ``percents``
    are values already stored in percent (unit contains ``%``)."""

    numbers: frozenset[Decimal]
    dates: frozenset[str]
    ratios: frozenset[Decimal] = frozenset()
    percents: frozenset[Decimal] = frozenset()

    @classmethod
    def of(cls, values: Iterable[Value | tuple[Value, str]]) -> AllowedValues:
        """Build from bare values or ``(value, unit)`` pairs (units come from Fact/RuleResult).

        Bare values have no unit: a ``Decimal`` in (0, 1] is treated as a ratio, nothing is
        treated as already-in-percent. Pass ``(value, unit)`` pairs to be precise.
        """
        nums: set[Decimal] = set()
        ratios: set[Decimal] = set()
        percents: set[Decimal] = set()
        dates: set[str] = set()
        for item in values:
            raw, unit = item if isinstance(item, tuple) else (item, None)
            if raw is None or isinstance(raw, bool):
                continue
            dec: Decimal | None = None
            if isinstance(raw, (Decimal, int)):
                dec = Decimal(raw)
            elif isinstance(raw, str):
                dates |= _date_forms(raw)
                try:
                    dec = Decimal(raw.replace(",", ""))
                except InvalidOperation:
                    dec = None
                if dec is not None and not dec.is_finite():
                    dec = None
            if dec is None:
                continue
            nums.add(dec)
            if _is_ratio_unit(unit, dec, raw):
                ratios.add(dec)
            if unit is not None and "%" in unit:
                percents.add(dec)
        return cls(frozenset(nums), frozenset(dates), frozenset(ratios), frozenset(percents))

    def supports(self, mention: NumberMention) -> bool:
        if mention.date is not None:
            return mention.date in self.dates
        if mention.percent:
            if any(_rounds_to(r * 100, mention.mantissa) for r in self.ratios):
                return True
            return mention.mantissa in self.percents
        if mention.multiplier != _ONE:
            return any(_rounds_to(a / mention.multiplier, mention.mantissa) for a in self.numbers)
        return mention.mantissa in self.numbers


@dataclass(frozen=True)
class NumericViolation:
    mention: str
    reason: str = "number not in allowed set (possible LLM arithmetic or hallucination)"


def check_numeric_subset(
    text: str, allowed: Iterable[Value | tuple[Value, str]] | AllowedValues
) -> list[NumericViolation]:
    """No-LLM-arithmetic check: every number in ``text`` must be in ``allowed``."""
    allowed_set = allowed if isinstance(allowed, AllowedValues) else AllowedValues.of(allowed)
    return [NumericViolation(m.raw) for m in extract_numbers(text) if not allowed_set.supports(m)]


def allowed_values(
    facts: Iterable[Fact] | Mapping[str, Fact], rule_results: Iterable[RuleResult]
) -> AllowedValues:
    """Every value the writer was given (non-MISSING facts + rule outputs), with units."""
    fact_list = list(facts.values() if isinstance(facts, Mapping) else facts)
    pairs: list[tuple[Value, str]] = [
        (f.value, f.unit) for f in fact_list if f.status is not FactStatus.MISSING
    ]
    pairs += [(r.value, r.unit) for r in rule_results]
    return AllowedValues.of(pairs)


# --------------------------------------------------------------------------- memo validation


@dataclass(frozen=True)
class StatementIssue:
    index: int
    text: str
    kind: str
    unknown_ids: tuple[str, ...] = ()
    unsupported_numbers: tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class CitationReport:
    total_statements: int
    issues: tuple[StatementIssue, ...]

    @property
    def unsupported(self) -> tuple[StatementIssue, ...]:
        return self.issues

    @property
    def unsupported_count(self) -> int:
        return len(self.issues)

    @property
    def unsupported_rate(self) -> float:
        return 0.0 if self.total_statements == 0 else len(self.issues) / self.total_statements

    @property
    def ok(self) -> bool:
        return not self.issues

    def to_dict(self) -> dict[str, object]:
        return {
            "total_statements": self.total_statements,
            "unsupported_count": self.unsupported_count,
            "unsupported_rate": self.unsupported_rate,
            "issues": [
                {
                    "index": i.index,
                    "text": i.text,
                    "kind": i.kind,
                    "unknown_ids": list(i.unknown_ids),
                    "unsupported_numbers": list(i.unsupported_numbers),
                    "reason": i.reason,
                }
                for i in self.issues
            ],
        }


def validate(
    memo: Memo,
    facts: Iterable[Fact] | Mapping[str, Fact],
    rule_results: Iterable[RuleResult],
    *,
    include_rule_inputs: bool = True,
    extra_allowed: Iterable[Value | tuple[Value, str]] = (),
) -> CitationReport:
    """Check every memo statement against the facts and rule outputs it references.

    ``include_rule_inputs``: a statement citing a rule may also quote that rule's input
    facts (e.g. ``[R_EMI]`` may restate the loan amount). ``extra_allowed`` lets the caller
    whitelist explicit policy constants (e.g. the 6-month statement window); keep it small
    and log it, because anything listed there bypasses the check.
    """
    fact_list = list(facts.values() if isinstance(facts, Mapping) else facts)
    fact_by_id = {f.id: f for f in fact_list}
    rule_by_id = {r.rule_id: r for r in rule_results}
    extra = list(extra_allowed)
    issues: list[StatementIssue] = []

    def fact_pair(fid: str) -> list[tuple[Value, str]]:
        fact = fact_by_id.get(fid)
        if fact is None or fact.status is FactStatus.MISSING:
            return []
        return [(fact.value, fact.unit)]

    for idx, stmt in enumerate(memo.statements):
        unknown = tuple(i for i in stmt.fact_ids if i not in fact_by_id and i not in rule_by_id)
        values: list[Value | tuple[Value, str]] = list(extra)
        for ref in stmt.fact_ids:
            if ref in fact_by_id:
                values += fact_pair(ref)
            elif ref in rule_by_id:
                rule = rule_by_id[ref]
                values.append((rule.value, rule.unit))
                if include_rule_inputs:
                    for fid in rule.input_fact_ids:
                        values += fact_pair(fid)
        allowed = AllowedValues.of(values)
        bad_numbers = tuple(m.raw for m in extract_numbers(stmt.text) if not allowed.supports(m))
        reasons = []
        if unknown:
            reasons.append("references unknown fact/rule ids")
        if stmt.kind in (StatementKind.FACT, StatementKind.RULE) and not stmt.fact_ids:
            reasons.append("FACT/RULE statement without references")  # pragma: no cover
        if bad_numbers:
            reasons.append("numbers not supported by referenced facts/rule outputs")
        if reasons:
            issues.append(
                StatementIssue(
                    idx, stmt.text, stmt.kind.value, unknown, bad_numbers, "; ".join(reasons)
                )
            )
    return CitationReport(len(memo.statements), tuple(issues))


__all__ = [
    "AllowedValues",
    "CitationReport",
    "NumberMention",
    "NumericViolation",
    "StatementIssue",
    "allowed_values",
    "check_numeric_subset",
    "extract_numbers",
    "validate",
]
