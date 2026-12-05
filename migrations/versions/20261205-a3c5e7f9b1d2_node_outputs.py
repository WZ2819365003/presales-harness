"""Final output text for each node of the workbench tree."""

import sqlalchemy as sa
from alembic import op

revision = "a3c5e7f9b1d2"  # pragma: allowlist secret
down_revision = "f09a35c7d612"  # pragma: allowlist secret
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create node_outputs."""
    op.create_table(
        "node_outputs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "run_id", sa.String(40), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("node", sa.String(10), nullable=False),
        sa.Column("parent", sa.String(10), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("source", sa.String(300), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.UniqueConstraint("run_id", "node"),
    )
    op.create_index("ix_node_outputs_run_id", "node_outputs", ["run_id"])


def downgrade() -> None:
    """Drop node_outputs."""
    op.drop_index("ix_node_outputs_run_id", table_name="node_outputs")
    op.drop_table("node_outputs")
