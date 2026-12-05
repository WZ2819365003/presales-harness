"""Board card id for each node output row."""

import sqlalchemy as sa
from alembic import op

revision = "b4d6f8a0c2e3"  # pragma: allowlist secret
down_revision = "a3c5e7f9b1d2"  # pragma: allowlist secret
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add node_outputs.card."""
    op.add_column("node_outputs", sa.Column("card", sa.String(40), nullable=True))


def downgrade() -> None:
    """Drop node_outputs.card."""
    op.drop_column("node_outputs", "card")
