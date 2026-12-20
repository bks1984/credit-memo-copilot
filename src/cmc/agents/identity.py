"""Identity agent: cross-checks applicant name / DOB across documents.

The application form is the reference. The bureau report (name, DOB) and the ITR (name) are
compared against it. Any disagreement turns F01 / F02 into a CONFLICT fact citing the
application line and every disagreeing source line; the agent never picks a winner.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from cmc.agents.application import parse_name
from cmc.agents.base import ParseError, conflict, find, label_re, parse_ddmmyyyy
from cmc.models import Citation, Document, Fact, FactStatus

NAME_RE = label_re("Name")
DOB_RE = label_re("Date of Birth")


def _norm_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def _disagreeing(
    doc: Document | None,
    pattern: re.Pattern[str],
    convert: Callable[[str], Any],
    reference: Any,
    key: Callable[[Any], Any] = lambda v: v,
) -> list[Citation]:
    """Citations for lines in ``doc`` whose value differs from ``reference``."""
    if doc is None:
        return []
    out = []
    for ref, m in find(doc, pattern):
        try:
            value = convert(m.group("value"))
        except ParseError:
            out.append(ref.cite())  # an unreadable identity line is itself a discrepancy
            continue
        if key(value) != key(reference):
            out.append(ref.cite())
    return out


def reconcile(
    facts: dict[str, Fact],
    bureau: Document | None,
    itr: Document | None = None,
) -> dict[str, Fact]:
    """Return a copy of ``facts`` with F01/F02 turned into CONFLICT where sources disagree."""
    out = dict(facts)
    name = facts.get("F01")
    if name is not None and name.status is FactStatus.OK:
        others = _disagreeing(bureau, NAME_RE, parse_name, name.value, _norm_name)
        others += _disagreeing(itr, NAME_RE, parse_name, name.value, _norm_name)
        if others:
            out["F01"] = conflict("F01", [*name.citations, *others])
    dob = facts.get("F02")
    if dob is not None and dob.status is FactStatus.OK:
        others = _disagreeing(bureau, DOB_RE, parse_ddmmyyyy, dob.value)
        if others:
            out["F02"] = conflict("F02", [*dob.citations, *others])
    return out
