"""replace local Ollama connection with hosted LLM

Revision ID: 5b1e2d7a9f30
Revises: c3401e854c0a
Create Date: 2026-11-27 12:30:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "5b1e2d7a9f30"
down_revision: str | Sequence[str] | None = "c3401e854c0a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # An Ollama URL on a laptop means nothing to a hosted LLM, so start the step fresh.
    op.execute("DELETE FROM credentials WHERE kind = 'ollama'")
    op.execute("DELETE FROM setup_progress WHERE step_key IN ('ollama_install', 'ollama_test')")


def downgrade() -> None:
    op.execute("DELETE FROM credentials WHERE kind = 'llm'")
    op.execute("DELETE FROM setup_progress WHERE step_key IN ('llm_key', 'llm_test')")
