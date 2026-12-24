"""instant alerts for strong matches

Revision ID: 8e2f4b6c1d90
Revises: 5c0e1a9d7b21
Create Date: 2026-12-24 06:20:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8e2f4b6c1d90"
down_revision: str | Sequence[str] | None = "5c0e1a9d7b21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("matches", schema=None) as batch_op:
        batch_op.add_column(sa.Column("alerted_at", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("preferences", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("notify_matches", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch_op.add_column(
            sa.Column("alert_threshold", sa.Integer(), nullable=False, server_default="80")
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("preferences", schema=None) as batch_op:
        batch_op.drop_column("alert_threshold")
        batch_op.drop_column("notify_matches")
    with op.batch_alter_table("matches", schema=None) as batch_op:
        batch_op.drop_column("alerted_at")
