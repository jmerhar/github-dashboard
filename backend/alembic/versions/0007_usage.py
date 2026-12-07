"""GitHub's billing usage for Actions, a line per day, product and repository.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "usage_item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("month", sa.String(length=7), nullable=False),
        sa.Column("date", sa.DateTime(), nullable=False),
        sa.Column("product", sa.String(length=50), nullable=False),
        sa.Column("sku", sa.String(length=100), nullable=False),
        sa.Column("unit", sa.String(length=50), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("gross", sa.Float(), nullable=False),
        sa.Column("discount", sa.Float(), nullable=False),
        sa.Column("net", sa.Float(), nullable=False),
        sa.Column("repo", sa.String(length=100), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_item")),
    )
    with op.batch_alter_table("usage_item", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_usage_item_month"), ["month"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("usage_item", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_usage_item_month"))

    op.drop_table("usage_item")
