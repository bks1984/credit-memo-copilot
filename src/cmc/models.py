"""Core domain models for Credit Memo Copilot.

Design rules encoded here:
- Every extracted Fact carries Citation(s) back to a document page (unless MISSING).
- Numbers are Decimal, computed by the deterministic rules engine, never by the LLM.
- The AI only *recommends* (Recommendation enum). There is deliberately no final-decision
  field anywhere: the credit officer decides outside the model.

All models are frozen dataclasses with validation in ``__post_init__`` and
``to_dict`` / ``from_dict`` helpers for a lossless JSON round-trip. ``from_dict`` raises
:class:`ModelValidationError` (naming the field) for missing keys or bad enum values.

ID conventions:
- Fact ids are prefixed ``F`` (e.g. ``F01``, ``F12``).
- Rule ids are prefixed ``R`` (e.g. ``R_EMI``, ``R_FOIR``, ``R_LTV``).
  Memo statements reference either kind in ``fact_ids``.

Citations on a MISSING fact are allowed: they point to where the value was expected
(e.g. the document page that should have contained it).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

DEFAULT_DECISION_NOTE = "Decision: pending credit officer"

# A Fact / RuleResult value: Decimal for money and ratios, int, str, bool, or None.
Value = Decimal | int | str | bool | None


class ModelValidationError(ValueError):
    """Raised when a model is constructed with invalid data."""


class FactStatus(StrEnum):
    OK = "OK"
    MISSING = "MISSING"
    CONFLICT = "CONFLICT"


class Recommendation(StrEnum):
    """What the copilot recommends. It never approves or rejects a loan by itself."""

    RECOMMEND_APPROVE = "RECOMMEND_APPROVE"
    REFER = "REFER"
    RECOMMEND_DECLINE = "RECOMMEND_DECLINE"


class StatementKind(StrEnum):
    FACT = "FACT"  # restates an extracted fact; must reference fact ids
    RULE = "RULE"  # restates a rule-engine output; must reference rule/fact ids
    RISK = "RISK"  # a risk flag or deviation
    NARRATIVE = "NARRATIVE"  # connective text; must not contain unsupported numbers
    RECOMMENDATION = "RECOMMENDATION"


_KINDS_REQUIRING_REFS = {StatementKind.FACT, StatementKind.RULE}


# --------------------------------------------------------------------------- helpers


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise ModelValidationError(msg)


def _non_empty_str(value: Any, name: str) -> None:
    _require(isinstance(value, str) and value.strip() != "", f"{name} must be a non-empty string")


def _field(data: Any, key: str, owner: str, default: Any = ...) -> Any:
    """Fetch ``data[key]`` or raise ModelValidationError naming ``owner.key``."""
    _require(isinstance(data, dict), f"{owner}: expected a dict, got {type(data).__name__}")
    if key in data:
        return data[key]
    if default is not ...:
        return default
    raise ModelValidationError(f"{owner}.{key} is required")


def _enum(enum_cls: type, raw: Any, name: str) -> Any:
    try:
        return enum_cls(raw)
    except ValueError as exc:
        allowed = ", ".join(m.value for m in enum_cls)
        raise ModelValidationError(f"{name}: invalid value {raw!r} (allowed: {allowed})") from exc


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _freeze(obj: Any, name: str, value: Any) -> tuple:
    """Coerce a list/tuple attribute to a tuple on a frozen dataclass."""
    _require(isinstance(value, (list, tuple)), f"{name} must be a list or tuple")
    frozen = tuple(value)
    object.__setattr__(obj, name, frozen)
    return frozen


def _check_value(value: Any, name: str) -> None:
    _require(
        value is None or isinstance(value, (Decimal, int, str, bool)),
        f"{name} must be Decimal, int, str, bool or None (got {type(value).__name__})",
    )
    _require(not isinstance(value, float), f"{name} must not be float; use Decimal")
    if isinstance(value, Decimal):
        _require(value.is_finite(), f"{name} must be a finite Decimal")


def encode_value(value: Value) -> dict[str, Any]:
    """Encode a value as JSON-safe ``{"type": ..., "value": ...}``. Decimal -> string."""
    if value is None:
        return {"type": "null", "value": None}
    if isinstance(value, bool):
        return {"type": "bool", "value": value}
    if isinstance(value, Decimal):
        return {"type": "decimal", "value": str(value)}
    if isinstance(value, int):
        return {"type": "int", "value": value}
    if isinstance(value, str):
        return {"type": "str", "value": value}
    raise ModelValidationError(f"cannot encode value of type {type(value).__name__}")


def decode_value(data: dict[str, Any]) -> Value:
    """Inverse of :func:`encode_value`."""
    _require(isinstance(data, dict) and "type" in data, "encoded value must be a dict with 'type'")
    kind, raw = data["type"], data.get("value")
    if kind == "null":
        return None
    if kind == "decimal":
        _require(isinstance(raw, str), f"decimal value must be a string, got {raw!r}")
        try:
            dec = Decimal(raw)
        except InvalidOperation as exc:
            raise ModelValidationError(f"invalid decimal: {raw!r}") from exc
        _require(dec.is_finite(), f"decimal must be finite, got {raw!r}")
        return dec
    if kind == "int":
        _require(_is_int(raw), f"invalid int: {raw!r}")
        return raw
    if kind == "bool":
        _require(isinstance(raw, bool), f"invalid bool: {raw!r}")
        return raw
    if kind == "str":
        _require(isinstance(raw, str), f"invalid str: {raw!r}")
        return raw
    raise ModelValidationError(f"unknown value type: {kind!r}")


# --------------------------------------------------------------------------- documents


@dataclass(frozen=True)
class Page:
    number: int
    text: str

    def __post_init__(self) -> None:
        _require(_is_int(self.number) and self.number >= 1, "Page.number must be an int >= 1")
        _require(isinstance(self.text, str), "Page.text must be a string")

    def to_dict(self) -> dict[str, Any]:
        return {"number": self.number, "text": self.text}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Page:
        o = "Page"
        return cls(number=_field(data, "number", o), text=_field(data, "text", o))


@dataclass(frozen=True)
class Document:
    doc_id: str
    doc_type: str
    pages: tuple[Page, ...]

    def __post_init__(self) -> None:
        _non_empty_str(self.doc_id, "Document.doc_id")
        _non_empty_str(self.doc_type, "Document.doc_type")
        pages = _freeze(self, "pages", self.pages)
        _require(len(pages) >= 1, "Document.pages must not be empty")
        _require(all(isinstance(p, Page) for p in pages), "Document.pages must contain Page")
        numbers = [p.number for p in pages]
        _require(
            numbers == list(range(1, len(pages) + 1)),
            f"Document {self.doc_id} pages must be numbered 1..n contiguously (got {numbers})",
        )

    def page(self, number: int) -> Page:
        """Return page ``number`` (1-based); raises KeyError if absent."""
        if not _is_int(number) or not 1 <= number <= len(self.pages):
            raise KeyError(f"{self.doc_id} has no page {number}")
        return self.pages[number - 1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "doc_type": self.doc_type,
            "pages": [p.to_dict() for p in self.pages],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Document:
        o = "Document"
        return cls(
            doc_id=_field(data, "doc_id", o),
            doc_type=_field(data, "doc_type", o),
            pages=tuple(Page.from_dict(p) for p in _field(data, "pages", o)),
        )


@dataclass(frozen=True)
class Citation:
    doc_id: str
    page: int
    quote: str

    def __post_init__(self) -> None:
        _non_empty_str(self.doc_id, "Citation.doc_id")
        _require(_is_int(self.page) and self.page >= 1, "Citation.page must be an int >= 1")
        _non_empty_str(self.quote, "Citation.quote")

    def to_dict(self) -> dict[str, Any]:
        return {"doc_id": self.doc_id, "page": self.page, "quote": self.quote}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Citation:
        o = "Citation"
        return cls(
            doc_id=_field(data, "doc_id", o),
            page=_field(data, "page", o),
            quote=_field(data, "quote", o),
        )


# --------------------------------------------------------------------------- facts & rules


@dataclass(frozen=True)
class Fact:
    id: str
    name: str
    value: Value
    unit: str = ""
    citations: tuple[Citation, ...] = ()
    status: FactStatus = FactStatus.OK

    def __post_init__(self) -> None:
        _non_empty_str(self.id, "Fact.id")
        _non_empty_str(self.name, "Fact.name")
        _require(isinstance(self.unit, str), "Fact.unit must be a string")
        _check_value(self.value, "Fact.value")
        cits = _freeze(self, "citations", self.citations)
        _require(all(isinstance(c, Citation) for c in cits), "Fact.citations must be Citation")
        if isinstance(self.status, str) and not isinstance(self.status, FactStatus):
            object.__setattr__(self, "status", _enum(FactStatus, self.status, "Fact.status"))
        _require(isinstance(self.status, FactStatus), "Fact.status must be a FactStatus")
        if self.status is FactStatus.OK:
            _require(self.value is not None, f"Fact {self.id}: OK fact must have a value")
            _require(len(cits) >= 1, f"Fact {self.id}: OK fact must have at least one citation")
        elif self.status is FactStatus.MISSING:
            _require(self.value is None, f"Fact {self.id}: MISSING fact must have value None")
        else:  # CONFLICT
            _require(len(cits) >= 1, f"Fact {self.id}: CONFLICT fact must cite its sources")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "value": encode_value(self.value),
            "unit": self.unit,
            "citations": [c.to_dict() for c in self.citations],
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Fact:
        o = "Fact"
        return cls(
            id=_field(data, "id", o),
            name=_field(data, "name", o),
            value=decode_value(_field(data, "value", o)),
            unit=_field(data, "unit", o, ""),
            citations=tuple(Citation.from_dict(c) for c in _field(data, "citations", o, [])),
            status=_enum(FactStatus, _field(data, "status", o, "OK"), "Fact.status"),
        )


@dataclass(frozen=True)
class RuleResult:
    """Output of the deterministic rules engine (not the LLM)."""

    rule_id: str
    rule_version: str
    name: str
    value: Value
    unit: str = ""
    input_fact_ids: tuple[str, ...] = ()
    passed: bool | None = None  # None = not applicable / abstained
    note: str = ""

    def __post_init__(self) -> None:
        _non_empty_str(self.rule_id, "RuleResult.rule_id")
        _non_empty_str(self.rule_version, "RuleResult.rule_version")
        _non_empty_str(self.name, "RuleResult.name")
        _require(isinstance(self.unit, str), "RuleResult.unit must be a string")
        _check_value(self.value, "RuleResult.value")
        ids = _freeze(self, "input_fact_ids", self.input_fact_ids)
        _require(
            all(isinstance(i, str) and i for i in ids),
            "RuleResult.input_fact_ids must be non-empty strings",
        )
        _require(self.passed is None or isinstance(self.passed, bool), "passed must be bool|None")
        _require(isinstance(self.note, str), "RuleResult.note must be a string")

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "rule_version": self.rule_version,
            "name": self.name,
            "value": encode_value(self.value),
            "unit": self.unit,
            "input_fact_ids": list(self.input_fact_ids),
            "passed": self.passed,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RuleResult:
        o = "RuleResult"
        return cls(
            rule_id=_field(data, "rule_id", o),
            rule_version=_field(data, "rule_version", o),
            name=_field(data, "name", o),
            value=decode_value(_field(data, "value", o)),
            unit=_field(data, "unit", o, ""),
            input_fact_ids=tuple(_field(data, "input_fact_ids", o, [])),
            passed=_field(data, "passed", o, None),
            note=_field(data, "note", o, ""),
        )


# --------------------------------------------------------------------------- memo


@dataclass(frozen=True)
class MemoStatement:
    text: str
    fact_ids: tuple[str, ...] = ()  # fact ids and/or rule ids this statement relies on
    kind: StatementKind = StatementKind.NARRATIVE
    section: str = ""  # memo section heading used for rendering (presentation only)

    def __post_init__(self) -> None:
        _non_empty_str(self.text, "MemoStatement.text")
        _require(isinstance(self.section, str), "MemoStatement.section must be a string")
        ids = _freeze(self, "fact_ids", self.fact_ids)
        _require(
            all(isinstance(i, str) and i for i in ids),
            "MemoStatement.fact_ids must be non-empty strings",
        )
        if isinstance(self.kind, str) and not isinstance(self.kind, StatementKind):
            object.__setattr__(self, "kind", _enum(StatementKind, self.kind, "MemoStatement.kind"))
        _require(isinstance(self.kind, StatementKind), "MemoStatement.kind must be StatementKind")
        if self.kind in _KINDS_REQUIRING_REFS:
            _require(len(ids) >= 1, f"{self.kind.value} statement must reference fact/rule ids")

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "fact_ids": list(self.fact_ids),
            "kind": self.kind.value,
            "section": self.section,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoStatement:
        o = "MemoStatement"
        return cls(
            text=_field(data, "text", o),
            fact_ids=tuple(_field(data, "fact_ids", o, [])),
            kind=_enum(StatementKind, _field(data, "kind", o, "NARRATIVE"), "MemoStatement.kind"),
            section=_field(data, "section", o, ""),
        )


@dataclass(frozen=True)
class Memo:
    """Draft credit memo. Carries a recommendation only; the officer records the decision."""

    case_id: str
    statements: tuple[MemoStatement, ...]
    recommendation: Recommendation
    risk_flags: tuple[str, ...] = ()
    writer: str = "template"
    decision_note: str = field(default=DEFAULT_DECISION_NOTE)

    def __post_init__(self) -> None:
        _non_empty_str(self.case_id, "Memo.case_id")
        stmts = _freeze(self, "statements", self.statements)
        _require(len(stmts) >= 1, "Memo.statements must not be empty")
        _require(
            all(isinstance(s, MemoStatement) for s in stmts), "statements must be MemoStatement"
        )
        if isinstance(self.recommendation, str) and not isinstance(
            self.recommendation, Recommendation
        ):
            object.__setattr__(
                self,
                "recommendation",
                _enum(Recommendation, self.recommendation, "Memo.recommendation"),
            )
        _require(
            isinstance(self.recommendation, Recommendation),
            "Memo.recommendation must be a Recommendation",
        )
        flags = _freeze(self, "risk_flags", self.risk_flags)
        _require(all(isinstance(f, str) and f for f in flags), "risk_flags must be non-empty str")
        _non_empty_str(self.writer, "Memo.writer")
        _require(
            self.decision_note == DEFAULT_DECISION_NOTE,
            f"Memo.decision_note must be {DEFAULT_DECISION_NOTE!r}; the credit officer decides",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "statements": [s.to_dict() for s in self.statements],
            "recommendation": self.recommendation.value,
            "risk_flags": list(self.risk_flags),
            "writer": self.writer,
            "decision_note": self.decision_note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Memo:
        o = "Memo"
        return cls(
            case_id=_field(data, "case_id", o),
            statements=tuple(MemoStatement.from_dict(s) for s in _field(data, "statements", o)),
            recommendation=_enum(
                Recommendation, _field(data, "recommendation", o), "Memo.recommendation"
            ),
            risk_flags=tuple(_field(data, "risk_flags", o, [])),
            writer=_field(data, "writer", o, "template"),
            decision_note=_field(data, "decision_note", o, DEFAULT_DECISION_NOTE),
        )


__all__ = [
    "DEFAULT_DECISION_NOTE",
    "Citation",
    "Document",
    "Fact",
    "FactStatus",
    "Memo",
    "MemoStatement",
    "ModelValidationError",
    "Page",
    "Recommendation",
    "RuleResult",
    "StatementKind",
    "Value",
    "decode_value",
    "encode_value",
]
