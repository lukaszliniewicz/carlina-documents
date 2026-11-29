from __future__ import annotations

from iarf_assistant.addons.translator.source_drift import (
    SOURCE_SYNC_CONTRACT,
    not_compared,
    revision_recorded,
    source_sync_state,
)

CAPTURED = {"review_revision": "a" * 64, "review_schema": "schema-v1"}


def _current(revision: str | None, schema: str = "schema-v1") -> dict[str, object]:
    return {
        "document_id": "doc-1",
        "status": "completed" if revision else "processing",
        "review_revision": revision,
        "review_schema": schema,
    }


def test_unchanged_and_corrected_documents() -> None:
    assert source_sync_state(
        captured_provenance=CAPTURED, current=_current("a" * 64)
    ) == {
        "contract": SOURCE_SYNC_CONTRACT,
        "state": "current",
        "captured_revision": "a" * 64,
        "current_revision": "a" * 64,
    }
    assert (
        source_sync_state(captured_provenance=CAPTURED, current=_current("b" * 64))[
            "state"
        ]
        == "changed"
    )


def test_unrecorded_or_incomparable_revisions_are_unknown() -> None:
    older = source_sync_state(
        captured_provenance={"knowledge_source_id": "k"}, current=_current("b" * 64)
    )
    schema = source_sync_state(
        captured_provenance=CAPTURED, current=_current("b" * 64, "schema-v2")
    )

    assert (older["state"], older.get("reason")) == ("unknown", "revision_not_recorded")
    assert (schema["state"], schema.get("reason")) == (
        "unknown",
        "review_schema_changed",
    )
    assert not_compared("operation_active") == {
        "contract": SOURCE_SYNC_CONTRACT,
        "state": "unknown",
        "reason": "operation_active",
    }


def test_missing_or_incomplete_documents_are_unavailable() -> None:
    missing = source_sync_state(captured_provenance=CAPTURED, current=None)
    processing = source_sync_state(captured_provenance=CAPTURED, current=_current(None))

    assert (missing["state"], missing.get("reason")) == (
        "unavailable",
        "document_unavailable",
    )
    assert (processing["state"], processing.get("reason")) == (
        "unavailable",
        "document_not_completed",
    )
    assert "current_revision" not in processing


def test_revision_recorded_needs_both_revision_and_schema() -> None:
    assert revision_recorded(CAPTURED)
    assert not revision_recorded({"review_revision": "a" * 64})
    assert not revision_recorded({"review_schema": "schema-v1", "review_revision": ""})
    assert not revision_recorded(None)
