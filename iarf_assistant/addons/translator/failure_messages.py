"""Say why a Translator job ended, and what helps, without any source text."""

from __future__ import annotations

from carlina.core.export_problems import export_problem

from ...core.task_queue import WorkerLostError
from .trial_render import assembly_message

MAX_MESSAGE = 255  # An operation cannot store a longer one.
WORKER_FAILED = ("Translator operation failed.", "worker_failed")

_START_AGAIN = " Start the same step again."
_TOO_LARGE = (
    "The document is too large or too finely marked up for one project. Split it in "
    "the Document Processor, or remove markup that carries no text. Other model or "
    "batch settings do not help."
)
_BROKEN_MARKUP = (
    "The document has markup that a translation project cannot hold. Import or "
    "extract it again in the Document Processor, then make a new project."
)
_SEGMENTATION = (
    "The text could not be divided into sentences. Check that the sentence "
    "segmenter is ready." + _START_AGAIN
)
_MESSAGES = {
    "analysis-oversized-block": (
        "A block of this document is too long for the model that analyses it. Choose "
        "a model with a larger context window, or turn the analysis off."
    ),
    "block-analysis-retry-exhausted": (
        "The answer of the analysis could not be used, and neither could the second "
        "one. Try another model for the analysis, or turn the analysis off."
    ),
    "baseline-selection-conflict": (
        "The glossary or the saved context changed while the translation began."
        + _START_AGAIN
    ),
    "html-attribute-limit": _TOO_LARGE,
    "html-nesting-limit": _TOO_LARGE,
    "html-node-limit": _TOO_LARGE,
    "html-text-limit": _TOO_LARGE,
    "snapshot-html-size": _TOO_LARGE,
    "html-active-syntax": _BROKEN_MARKUP,
    "html-attribute-duplicate": _BROKEN_MARKUP,
    "html-stack-mismatch": _BROKEN_MARKUP,
    "html-stack-unclosed": _BROKEN_MARKUP,
    "html-tag-unknown": _BROKEN_MARKUP,
    "source-segmenter-identity-changed": (
        "The sentence segmenter was updated during the work." + _START_AGAIN
    ),
    "source-sentence-segmentation-failed": _SEGMENTATION,
    "source-sentence-segmentation-invalid": _SEGMENTATION,
    WorkerLostError.code: str(WorkerLostError()),
    "window-model-unready": (
        "The translation model is not ready. Check it in the settings." + _START_AGAIN
    ),
    "window-model-unselected": (
        "No translation model is chosen. Choose one in the settings." + _START_AGAIN
    ),
}


def operation_failure(error: BaseException) -> tuple[str, str]:
    """Return a sentence for the reader and a stable code for one failed job."""

    code = str(getattr(error, "code", ""))
    if code == "window-oversized-block":
        return (
            "The translation batch budget is too small for the next complete "
            "block with its glossary and its analysis or research dossier. "
            "Raise the budget and try again."
        ), "translation_batch_too_small"
    if code.startswith("target-document-"):
        message = f"This translation cannot be exported. {assembly_message(code)}"
        return message, "document_not_exportable"
    if problem := export_problem(error):
        text = problem.text if len(problem.text) <= MAX_MESSAGE else problem.message
        return text, problem.code.replace("-", "_")
    if message := _MESSAGES.get(code):
        return message, code.replace("-", "_")
    return WORKER_FAILED


__all__ = ["WORKER_FAILED", "operation_failure"]
