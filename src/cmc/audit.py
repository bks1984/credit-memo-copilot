"""Append-only JSONL audit trail (RBI MRM: traceability, monitoring; RAAI: Accountability).

One line per memo run. Records versions (policy/rules, prompt, model), the writer actually
used and any fallback, the kill-switch state, the recommendation and risk flags, a summary of
the citation check and placeholders for the officer's action (filled in by the HITL app).

Privacy: no document text and no injection payloads are stored; every free-text string is
passed through :func:`cmc.guardrails.pii.redact_text`. Inputs are identified by a SHA-256
hash of the raw document files. The default location ``audit/`` is git-ignored.

Tamper evidence: every record carries ``prev_hash`` = SHA-256 of the previous line's bytes
(:data:`GENESIS_HASH` for the first line), so editing or deleting a line breaks the chain;
:func:`verify_chain` checks it. This is evidence, not prevention: production should also ship
records to write-once storage.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cmc.agents.loader import DOC_FILES
from cmc.guardrails import pii

SCHEMA_VERSION = "1"
ENV_AUDIT_PATH = "CMC_AUDIT_PATH"
DEFAULT_AUDIT_PATH = Path("audit") / "audit_log.jsonl"

OFFICER_FIELDS = (
    "officer_action",  # APPROVE_MEMO | EDIT | REJECT | OVERRIDE (step 9)
    "officer_reason",
    "officer_edit_rate",
    "officer_citations_viewed",
    "officer_action_timestamp",
)

GENESIS_HASH = "0" * 64

REQUIRED_KEYS = (
    "schema_version",
    "run_id",
    "timestamp",
    "prev_hash",
    "case_id",
    "input_hash",
    "memo_sha256",
    "policy_sha256",
    "prompt_sha256",
    "policy_version",
    "rule_versions",
    "prompt_version",
    "model",
    "writer_requested",
    "writer_used",
    "fallback_reason",
    "ai_disabled",
    "recommendation",
    "recommendation_reasons",
    "risk_flags",
    "injection_findings",
    "citation_report",
    "pii_redactions",
    "latency_ms",
    *OFFICER_FIELDS,
)

# Keys whose values are machine-generated identifiers and must not be altered by redaction.
_NO_REDACT = {
    "input_hash",
    "timestamp",
    "schema_version",
    "run_id",
    "prev_hash",
    "memo_sha256",
    "policy_sha256",
    "prompt_sha256",
}


def default_audit_path() -> Path:
    return Path(os.environ.get(ENV_AUDIT_PATH) or DEFAULT_AUDIT_PATH)


def input_hash(case_dir: str | Path) -> str:
    """SHA-256 over the raw document files (name + bytes, fixed order). Ground-truth files
    are not part of the input and are excluded."""
    case_dir = Path(case_dir)
    h = hashlib.sha256()
    for _kind, (fname, _type) in DOC_FILES.items():
        path = case_dir / fname
        if path.is_file():
            data = path.read_bytes()
            h.update(fname.encode())
            h.update(len(data).to_bytes(8, "big"))
            h.update(data)
    return h.hexdigest()


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _redact(obj: Any, key: str | None = None) -> Any:
    if isinstance(obj, str):
        return obj if key in _NO_REDACT else pii.redact_text(obj)
    if isinstance(obj, Mapping):
        return {k: _redact(v, k) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_redact(v, key) for v in obj]
    return obj


def build_record(**fields: Any) -> dict[str, Any]:
    """Assemble a record with every required key (missing -> None), PII-redacted."""
    record: dict[str, Any] = {k: None for k in REQUIRED_KEYS}
    record["schema_version"] = SCHEMA_VERSION
    record["timestamp"] = utc_now()
    record.update(fields)
    return _redact(record)


def _last_line(path: Path) -> bytes | None:
    """Last non-empty line of ``path`` (bytes, without the newline), read from the end."""
    if not path.is_file() or path.stat().st_size == 0:
        return None
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        pos = fh.tell()
        buf = b""
        while pos > 0:
            step = min(8192, pos)
            pos -= step
            fh.seek(pos)
            buf = fh.read(step) + buf
            stripped = buf.rstrip(b"\r\n")
            if b"\n" in stripped:
                return stripped.rsplit(b"\n", 1)[1]
        stripped = buf.rstrip(b"\r\n")
        return stripped or None


def line_hash(line: bytes) -> str:
    return hashlib.sha256(line.rstrip(b"\r\n")).hexdigest()


def append_record(record: dict[str, Any], path: str | Path | None = None) -> Path:
    """Append one JSON line, chained to the previous line via ``prev_hash`` (set on
    ``record`` in place). Never rewrites or truncates existing lines."""
    target = Path(path) if path is not None else default_audit_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    last = _last_line(target)
    record["prev_hash"] = line_hash(last) if last else GENESIS_HASH
    line = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
    with open(target, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return target


def verify_chain(path: str | Path) -> tuple[bool, int | None]:
    """Check the ``prev_hash`` chain. Returns ``(True, None)`` or ``(False, bad_line_no)``
    (1-based) for the first line whose ``prev_hash`` does not match its predecessor."""
    prev = GENESIS_HASH
    with open(path, "rb") as fh:
        lines = [ln.rstrip(b"\r\n") for ln in fh if ln.strip()]
    for i, line in enumerate(lines, start=1):
        try:
            rec = json.loads(line)
        except ValueError:
            return False, i
        if not isinstance(rec, dict) or rec.get("prev_hash") != prev:
            return False, i
        prev = line_hash(line)
    return True, None


def read_records(path: str | Path) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


__all__ = [
    "DEFAULT_AUDIT_PATH",
    "GENESIS_HASH",
    "ENV_AUDIT_PATH",
    "OFFICER_FIELDS",
    "REQUIRED_KEYS",
    "SCHEMA_VERSION",
    "append_record",
    "build_record",
    "default_audit_path",
    "input_hash",
    "line_hash",
    "read_records",
    "utc_now",
    "verify_chain",
]
