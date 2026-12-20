"""Credit officer review: the human decision on an AI-assisted draft (FR-6, FR-7).

The copilot only *recommends*. The credit officer records the credit **decision** here
(:class:`Decision`), says whether they agree with the AI recommendation, may edit or reject
the draft memo, and must give a reason whenever they disagree, override or reject.

Each action is appended to the same hash-chained audit log as the memo run, as a record with
``record_type = "officer_action"`` linked by ``run_id``. Privacy: the reason is PII-redacted;
the edited memo text is **not** stored — only its SHA-256, the token-level edit rate against
the AI draft and a small diff summary.

Metrics (PRD section 7):

- edit rate = normalised token-level Levenshtein distance, AI draft Markdown -> final memo;
- override = the officer's decision is not the one the AI recommendation points to;
- automation-bias signal = agreement with the AI while zero citations were opened.

Pure module: no Streamlit import, so it is unit-testable.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from cmc import audit
from cmc.models import Recommendation

RECORD_TYPE = "officer_action"
MAX_REASON_CHARS = 2000


class ReviewValidationError(ValueError):
    """The officer action is incomplete or contradictory (e.g. disagreement without reason)."""


class Decision(StrEnum):
    """The credit decision. Only the officer sets this; no AI component produces it."""

    SANCTION = "SANCTION"
    DECLINE = "DECLINE"
    REFER_UP = "REFER_UP"  # escalate to a higher sanctioning authority
    REQUEST_INFO = "REQUEST_INFO"  # ask the applicant for more documents


class MemoAction(StrEnum):
    """What happened to the AI draft memo (``officer_action`` in the audit record)."""

    APPROVE_MEMO = "APPROVE_MEMO"  # draft accepted unchanged
    EDIT = "EDIT"  # draft accepted with edits
    REJECT = "REJECT"  # draft rejected (officer writes their own memo outside the tool)


# Decisions consistent with each AI recommendation. A decision outside this set is an override.
CONSISTENT: dict[Recommendation, frozenset[Decision]] = {
    Recommendation.RECOMMEND_APPROVE: frozenset({Decision.SANCTION}),
    Recommendation.RECOMMEND_DECLINE: frozenset({Decision.DECLINE}),
    Recommendation.REFER: frozenset({Decision.REFER_UP, Decision.REQUEST_INFO}),
}


@dataclass(frozen=True)
class OfficerAction:
    run_id: str
    case_id: str
    decision: Decision
    agrees_with_ai: bool
    reason: str = ""
    reject_draft: bool = False
    edited_memo: str | None = None  # None = draft not edited
    citations_viewed: int = 0
    time_on_case_s: float = 0.0

    def __post_init__(self) -> None:
        for name in ("run_id", "case_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ReviewValidationError(f"{name} must be a non-empty string")
        try:
            object.__setattr__(self, "decision", Decision(self.decision))
        except ValueError as exc:
            raise ReviewValidationError(f"unknown decision: {self.decision!r}") from exc
        if not isinstance(self.agrees_with_ai, bool):
            raise ReviewValidationError("agrees_with_ai must be a bool")
        if not isinstance(self.reject_draft, bool):
            raise ReviewValidationError("reject_draft must be a bool")
        if not isinstance(self.reason, str):
            raise ReviewValidationError("reason must be a string")
        if self.edited_memo is not None and not isinstance(self.edited_memo, str):
            raise ReviewValidationError("edited_memo must be a string or None")
        if (
            isinstance(self.citations_viewed, bool)
            or not isinstance(self.citations_viewed, int)
            or self.citations_viewed < 0
        ):
            raise ReviewValidationError("citations_viewed must be a non-negative int")
        t = self.time_on_case_s
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or t < 0:
            raise ReviewValidationError("time_on_case_s must be a finite number >= 0")


@dataclass(frozen=True)
class ReviewOutcome:
    """Derived metrics for one officer action."""

    memo_action: MemoAction
    override: bool | None  # None when there was no AI recommendation (kill-switch)
    edit_distance: int
    ai_tokens: int
    final_tokens: int
    edit_rate: float
    zero_citation_agreement: bool


# --------------------------------------------------------------------------- edit rate

_TOKEN = re.compile(r"\S+")


def tokens(text: str) -> list[str]:
    """Tokens for the live officer edit rate: whitespace-separated, case-sensitive, Markdown
    kept as-is (``**F08**``, link targets and ``₹95,000`` are single tokens).

    The edit rate compares the **full rendered draft** shown in the app (including the AI
    disclosure banner, the Sources appendix and the final "Decision: pending credit officer"
    line) with what the officer submits, so deleting the banner or the decision line counts as
    an edit. Whitespace-only changes do not.

    Consistency with ``evals/metrics.py::edit_proxy``: the offline proxy compares the AI memo
    *body* (banner and Sources removed) with a reference officer memo, using lower-cased
    word / number tokens and a token cap. The two numbers measure the same idea but are not
    directly comparable; dashboards should not mix them."""
    return _TOKEN.findall(text or "")


def levenshtein(a: Sequence[str], b: Sequence[str]) -> int:
    """Token-level Levenshtein distance (insert / delete / substitute cost 1)."""
    # Trim the common prefix and suffix: officer edits are usually local, so this keeps the
    # O(n*m) core small for long memos.
    start = 0
    while start < len(a) and start < len(b) and a[start] == b[start]:
        start += 1
    end_a, end_b = len(a), len(b)
    while end_a > start and end_b > start and a[end_a - 1] == b[end_b - 1]:
        end_a -= 1
        end_b -= 1
    a, b = a[start:end_a], b[start:end_b]
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ta in enumerate(a, start=1):
        cur = [i] + [0] * len(b)
        for j, tb in enumerate(b, start=1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ta != tb))
        prev = cur
    return prev[-1]


def edit_rate(ai_draft: str, final: str) -> float:
    """Normalised token-level edit distance in [0, 1]: distance / max(token counts)."""
    a, b = tokens(ai_draft), tokens(final)
    longest = max(len(a), len(b))
    return 0.0 if longest == 0 else levenshtein(a, b) / longest


# --------------------------------------------------------------------------- validation


def is_override(decision: Decision, ai_recommendation: Recommendation | None) -> bool | None:
    if ai_recommendation is None:
        return None
    return Decision(decision) not in CONSISTENT[Recommendation(ai_recommendation)]


def assess(
    action: OfficerAction, ai_markdown: str, ai_recommendation: Recommendation | None
) -> ReviewOutcome:
    """Validate ``action`` against the AI draft and compute metrics.

    ``ai_recommendation=None`` means the AI produced no recommendation (kill-switch); then
    there is nothing to agree with or override. Raises :class:`ReviewValidationError`."""
    override = is_override(action.decision, ai_recommendation)
    reason = action.reason.strip()
    if override and action.agrees_with_ai:
        raise ReviewValidationError(
            f"Decision {action.decision.value} differs from the AI recommendation "
            f"{Recommendation(ai_recommendation).value}: mark it as a disagreement and give "
            "a reason."
        )
    disagrees = ai_recommendation is not None and not action.agrees_with_ai
    if (override or disagrees) and not reason:
        raise ReviewValidationError(
            "A reason is required when you disagree with or override the AI recommendation."
        )
    if action.reject_draft and not reason:
        raise ReviewValidationError("A reason is required when you reject the draft memo.")
    if len(reason) > MAX_REASON_CHARS:
        raise ReviewValidationError(f"Reason is longer than {MAX_REASON_CHARS} characters.")

    final = ai_markdown if action.edited_memo is None else action.edited_memo
    a, b = tokens(ai_markdown), tokens(final)
    dist = levenshtein(a, b)
    longest = max(len(a), len(b))
    rate = 0.0 if longest == 0 else dist / longest
    if action.reject_draft:
        memo_action = MemoAction.REJECT
    elif dist > 0:
        memo_action = MemoAction.EDIT
    else:
        memo_action = MemoAction.APPROVE_MEMO
    agreement = ai_recommendation is not None and action.agrees_with_ai
    return ReviewOutcome(
        memo_action=memo_action,
        override=override,
        edit_distance=dist,
        ai_tokens=len(a),
        final_tokens=len(b),
        edit_rate=round(rate, 4),
        zero_citation_agreement=agreement and action.citations_viewed == 0,
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_officer_record(
    action: OfficerAction,
    ai_markdown: str,
    ai_recommendation: Recommendation | None,
    run_memo_sha256: str | None = None,
) -> dict[str, Any]:
    """Audit record for ``action`` (validated). Free text is PII-redacted by
    :func:`cmc.audit.build_record`; hashes are added afterwards so redaction cannot touch
    them. The edited memo text itself is never stored.

    ``run_memo_sha256`` is the run record's ``memo_sha256`` (hash of the Memo object), stored
    as ``memo_sha256`` so the officer record names the exact draft it acted on;
    ``ai_draft_sha256`` is the hash of the rendered Markdown the officer saw."""
    outcome = assess(action, ai_markdown, ai_recommendation)
    record = audit.build_record(
        record_type=RECORD_TYPE,
        run_id=action.run_id,
        case_id=action.case_id,
        recommendation=(
            Recommendation(ai_recommendation).value if ai_recommendation is not None else None
        ),
        officer_action=outcome.memo_action.value,
        officer_decision=action.decision.value,
        officer_agrees_with_ai=action.agrees_with_ai if ai_recommendation is not None else None,
        officer_override=outcome.override,
        officer_reason=action.reason.strip() or None,
        officer_edit_rate=outcome.edit_rate,
        officer_edit_diff={
            "ai_tokens": outcome.ai_tokens,
            "final_tokens": outcome.final_tokens,
            "token_edit_distance": outcome.edit_distance,
        },
        officer_citations_viewed=action.citations_viewed,
        officer_zero_citation_agreement=outcome.zero_citation_agreement,
        officer_time_on_case_s=round(float(action.time_on_case_s), 1),
        officer_action_timestamp=audit.utc_now(),
    )
    final = ai_markdown if action.edited_memo is None else action.edited_memo
    record["memo_sha256"] = run_memo_sha256
    record["ai_draft_sha256"] = _sha256(ai_markdown)
    record["officer_memo_sha256"] = _sha256(final)
    return record


def check_run(
    action: OfficerAction, audit_path: str | Path | None, run_memo_sha256: str | None = None
) -> dict[str, Any]:
    """Check ``action`` against the audit log: the run exists, belongs to the same case, has
    not already been actioned by an officer and (if given) has the same ``memo_sha256``.
    Returns the run record. Reads the whole log (fine for a pilot-sized JSONL file)."""
    path = Path(audit_path) if audit_path is not None else audit.default_audit_path()
    records = audit.read_records(path) if path.is_file() else []
    runs = [r for r in records if r.get("run_id") == action.run_id and r.get("record_type") is None]
    if not runs:
        raise ReviewValidationError(
            f"Unknown run_id {action.run_id!r}: no memo run in the audit log."
        )
    run = runs[-1]
    if run.get("case_id") != audit.build_record(case_id=action.case_id)["case_id"]:
        raise ReviewValidationError("run_id belongs to a different case.")
    if run_memo_sha256 is not None and run.get("memo_sha256") != run_memo_sha256:
        raise ReviewValidationError("The draft memo does not match the audited run.")
    if any(
        r.get("record_type") == RECORD_TYPE and r.get("run_id") == action.run_id for r in records
    ):
        raise ReviewValidationError("This run has already been actioned by an officer.")
    return run


def log_officer_action(
    action: OfficerAction,
    ai_markdown: str,
    ai_recommendation: Recommendation | None,
    audit_path: str | Path | None = None,
    *,
    run_memo_sha256: str | None = None,
    verify_run: bool = False,
) -> dict[str, Any]:
    """Validate, build and append the officer-action record. Returns the record written.
    ``audit_path`` defaults to ``CMC_AUDIT_PATH`` / ``audit/audit_log.jsonl``. With
    ``verify_run=True`` the run is checked first (:func:`check_run`) and, if
    ``run_memo_sha256`` is not given, it is taken from the run record."""
    if verify_run:
        run = check_run(action, audit_path, run_memo_sha256)
        run_memo_sha256 = run_memo_sha256 or run.get("memo_sha256")
    record = build_officer_record(action, ai_markdown, ai_recommendation, run_memo_sha256)
    audit.append_record(record, audit_path)
    return record


__all__ = [
    "CONSISTENT",
    "RECORD_TYPE",
    "Decision",
    "MemoAction",
    "OfficerAction",
    "ReviewOutcome",
    "ReviewValidationError",
    "assess",
    "build_officer_record",
    "check_run",
    "edit_rate",
    "is_override",
    "levenshtein",
    "log_officer_action",
    "tokens",
]
