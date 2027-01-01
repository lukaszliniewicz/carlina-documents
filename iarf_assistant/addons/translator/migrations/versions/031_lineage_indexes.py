"""Index the references between revisions, attempts and segments of one table.

Revision ID: 031_lineage_indexes
Revises: 030_review_records

SQLite looks for the children of every row that it deletes. Without an index it
reads the whole table each time, for all projects, while nobody else can write.
"""

from __future__ import annotations

from alembic import op

revision = "031_lineage_indexes"
down_revision = "030_review_records"
branch_labels = None
depends_on = None

_INDEXES = (
    (
        "ix_translation_target_revision_parent",
        "translation_target_block_revision",
        "parent_revision_id",
    ),
    (
        "ix_translation_window_attempt_retry_of",
        "translation_window_attempt",
        "retry_of_attempt_id",
    ),
    (
        "ix_translation_window_attempt_rebase_of",
        "translation_window_attempt",
        "rebase_of_attempt_id",
    ),
    (
        "ix_translation_segment_merged_into",
        "translation_segment",
        "merged_into_id",
    ),
)


def upgrade() -> None:
    for name, table, column in _INDEXES:
        op.create_index(name, table, [column])


def downgrade() -> None:
    for name, table, _column in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
