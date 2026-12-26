"""stricter scores: checked, bonus, and the old score to compare with

Revision ID: 2d7a9e5f3c14
Revises: 8e2f4b6c1d90
Create Date: 2026-12-26 08:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2d7a9e5f3c14"
down_revision: str | Sequence[str] | None = "8e2f4b6c1d90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("matches", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("checked", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(sa.Column("bonus", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("previous_score", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("unchecked_sent_at", sa.DateTime(timezone=True), nullable=True)
        )
    op.execute("UPDATE matches SET previous_score = score")


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("matches", schema=None) as batch_op:
        batch_op.drop_column("unchecked_sent_at")
        batch_op.drop_column("previous_score")
        batch_op.drop_column("bonus")
        batch_op.drop_column("checked")
