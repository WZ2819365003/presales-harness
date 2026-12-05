"""Stable run event identities for detached readers."""

import sqlalchemy as sa
from alembic import op

revision = "f09a35c7d612"  # pragma: allowlist secret
down_revision = "e7b2a1c9d3f5"  # pragma: allowlist secret
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the journal version and stable sequence within each run."""
    op.add_column("runs", sa.Column("journal_version", sa.Integer(), nullable=True))
    op.add_column("events", sa.Column("run_seq", sa.Integer(), nullable=True))
    op.add_column("events", sa.Column("writer", sa.String(64), nullable=True))
    op.create_index("ix_events_run_seq", "events", ["run_id", "run_seq"], unique=True)


def downgrade() -> None:
    """Remove the journal metadata."""
    op.drop_index("ix_events_run_seq", table_name="events")
    op.drop_column("events", "writer")
    op.drop_column("events", "run_seq")
    op.drop_column("runs", "journal_version")
