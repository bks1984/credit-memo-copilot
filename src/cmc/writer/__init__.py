"""Memo writers: deterministic template (default) and optional Claude narrative writer.

Writers never compute numbers and never choose the recommendation; both come from the
rules engine. See :mod:`cmc.writer.base` for the interface and Markdown rendering.
"""

from cmc.writer.base import (
    MemoWriter,
    WriteOutcome,
    WriterContext,
    render_markdown,
    write_outcome,
)
from cmc.writer.claude_writer import ClaudeWriter
from cmc.writer.prompts import PROMPT_VERSION
from cmc.writer.template_writer import TemplateWriter

__all__ = [
    "PROMPT_VERSION",
    "ClaudeWriter",
    "MemoWriter",
    "TemplateWriter",
    "WriteOutcome",
    "WriterContext",
    "render_markdown",
    "write_outcome",
]
