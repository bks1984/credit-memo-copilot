"""Guardrails: injection detection, PII redaction, citation / numeric validation,
decision-language blocking, abstain-to-REFER and the AI kill-switch.

See ``docs/guardrails.md`` for the threat and regulatory mapping of each guardrail.
"""

from cmc.guardrails import (
    abstain,
    citations,
    decision_language,
    injection,
    killswitch,
    pii,
)

__all__ = ["abstain", "citations", "decision_language", "injection", "killswitch", "pii"]
