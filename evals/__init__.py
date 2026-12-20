"""Offline evaluation harness for Credit Memo Copilot.

Run everything with ``python -m evals.run_evals --offline``. See ``docs/ai_evals.md``.

- :mod:`evals.metrics` — per-case and aggregate quality metrics on the golden dataset;
- :mod:`evals.fairness` — counterfactual-twin consistency gate and parity report;
- :mod:`evals.redteam` — adversarial mutations of golden cases (``redteam_cases.yaml``);
- :mod:`evals.judge` — offline rubric judge, optional Claude judge, human-label calibration.
"""

from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
ROOT = EVALS_DIR.parent
GOLDEN_DIR = ROOT / "data" / "golden"
