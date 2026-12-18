"""mail parser version

Revision ID: 5c0e1a9d7b21
Revises: 1981402f3392
Create Date: 2026-12-18 06:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5c0e1a9d7b21"
down_revision: str | Sequence[str] | None = "1981402f3392"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("mail_cursors", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("parser_version", sa.Integer(), server_default="0", nullable=False)
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("mail_cursors", schema=None) as batch_op:
        batch_op.drop_column("parser_version")
