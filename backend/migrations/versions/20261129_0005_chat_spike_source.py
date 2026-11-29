"""chat spike source

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29 22:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("chat_spikes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("source_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("baseline", sa.Float(), nullable=True))
        batch_op.create_index(batch_op.f("ix_chat_spikes_source_id"), ["source_id"], unique=False)
        batch_op.create_foreign_key(
            batch_op.f("fk_chat_spikes_source_id_sources"),
            "sources",
            ["source_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("chat_spikes", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_chat_spikes_source_id_sources"), type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_chat_spikes_source_id"))
        batch_op.drop_column("baseline")
        batch_op.drop_column("source_id")
