"""insights: more numbers per post, a diagnosis per post, learned rules

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-02 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json() -> sa.types.TypeEngine[object]:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("post_metrics", schema=None) as batch_op:
        batch_op.add_column(sa.Column("avg_view_s", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("shares", sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column("subscribers", sa.BigInteger(), nullable=True))
        batch_op.add_column(
            sa.Column("source", sa.String(length=20), nullable=False, server_default="youtube")
        )
    with op.batch_alter_table("schedule_entries", schema=None) as batch_op:
        batch_op.add_column(sa.Column("diagnosis", _json(), nullable=True))
    op.create_table(
        "learned_rules",
        sa.Column("feature", sa.String(length=40), nullable=False),
        sa.Column("value", sa.String(length=120), nullable=False),
        sa.Column("effect", sa.Float(), nullable=False),
        sa.Column("posts", sa.Integer(), nullable=False),
        sa.Column("evidence", _json(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_learned_rules")),
        sa.UniqueConstraint("feature", "value", name="uq_learned_rules_feature_value"),
    )


def downgrade() -> None:
    op.drop_table("learned_rules")
    with op.batch_alter_table("schedule_entries", schema=None) as batch_op:
        batch_op.drop_column("diagnosis")
    with op.batch_alter_table("post_metrics", schema=None) as batch_op:
        batch_op.drop_column("source")
        batch_op.drop_column("subscribers")
        batch_op.drop_column("shares")
        batch_op.drop_column("avg_view_s")
