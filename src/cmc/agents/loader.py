"""Load a case directory's documents into :class:`cmc.models.Document` objects.

Only the raw document files are read (``app.json``, ``bank.json``, ``itr.json``,
``bureau.json``, ``prop.json``). Ground-truth files such as ``expected.json`` are never
touched, so extraction cannot leak the answers. A missing file simply means the document
is absent.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from cmc.models import Document

# document kind -> (file name, expected doc_type)
DOC_FILES: dict[str, tuple[str, str]] = {
    "app": ("app.json", "loan_application"),
    "bank": ("bank.json", "bank_statement"),
    "itr": ("itr.json", "itr"),
    "bureau": ("bureau.json", "bureau_report"),
    "prop": ("prop.json", "property_valuation"),
}


MAX_DOC_BYTES = 5 * 1024 * 1024  # 5 MB per document file


class DocumentLoadError(ValueError):
    """A document file exists but is not a valid document of the expected type."""


@dataclass(frozen=True)
class CaseDocuments:
    case_id: str
    docs: dict[str, Document] = field(default_factory=dict)  # keyed by kind ("app", ...)

    def get(self, kind: str) -> Document | None:
        return self.docs.get(kind)

    @property
    def absent(self) -> list[str]:
        return [k for k in DOC_FILES if k not in self.docs]


def load_document(path: Path, expected_type: str | None = None) -> Document:
    """Load one document file; any malformed input raises :class:`DocumentLoadError`."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise DocumentLoadError(f"cannot load document {path}: {exc}") from exc
    if size > MAX_DOC_BYTES:
        raise DocumentLoadError(f"{path}: {size} bytes exceeds the {MAX_DOC_BYTES}-byte limit")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        doc = Document.from_dict(data)
    except (
        OSError,
        ValueError,  # includes JSONDecodeError, UnicodeDecodeError, ModelValidationError
        TypeError,
        AttributeError,
        KeyError,
        RecursionError,
    ) as exc:
        raise DocumentLoadError(f"cannot load document {path}: {exc}") from exc
    if expected_type is not None and doc.doc_type != expected_type:
        raise DocumentLoadError(
            f"{path}: doc_type {doc.doc_type!r} does not match expected {expected_type!r}"
        )
    return doc


def load_case(case_dir: str | Path) -> CaseDocuments:
    case_dir = Path(case_dir)
    if not case_dir.is_dir():
        raise FileNotFoundError(f"case directory not found: {case_dir}")
    docs: dict[str, Document] = {}
    for kind, (fname, doc_type) in DOC_FILES.items():
        path = case_dir / fname
        if path.is_file():
            doc = load_document(path, doc_type)
            clash = [k for k, d in docs.items() if d.doc_id == doc.doc_id]
            if clash:
                raise DocumentLoadError(
                    f"{path}: duplicate doc_id {doc.doc_id!r} (also used by {clash[0]})"
                )
            docs[kind] = doc
    return CaseDocuments(case_dir.name, docs)
