"""schedule entries know their Short

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-02 08:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("schedule_entries", schema=None) as batch_op:
        batch_op.add_column(sa.Column("short_id", sa.Uuid(), nullable=True))
    op.execute(
        "UPDATE schedule_entries SET short_id = (SELECT short_versions.short_id "
        "FROM short_versions WHERE short_versions.id = schedule_entries.short_version_id)"
    )
    with op.batch_alter_table("schedule_entries", schema=None) as batch_op:
        batch_op.alter_column("short_id", existing_type=sa.Uuid(), nullable=False)
        batch_op.create_index(
            batch_op.f("ix_schedule_entries_short_id"), ["short_id"], unique=False
        )
        batch_op.create_foreign_key(
            batch_op.f("fk_schedule_entries_short_id_shorts"),
            "shorts",
            ["short_id"],
            ["id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    with op.batch_alter_table("schedule_entries", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("fk_schedule_entries_short_id_shorts"), type_="foreignkey"
        )
        batch_op.drop_index(batch_op.f("ix_schedule_entries_short_id"))
        batch_op.drop_column("short_id")
