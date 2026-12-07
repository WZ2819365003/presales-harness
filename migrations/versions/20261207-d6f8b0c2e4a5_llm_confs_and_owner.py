"""Personal LLM configs, the account's active config, and run owners."""

import sqlalchemy as sa
from alembic import op

revision = "d6f8b0c2e4a5"  # pragma: allowlist secret
down_revision = "c5e7a9b1d3f4"  # pragma: allowlist secret
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create llm_confs; add accounts.llm_conf and runs.owner."""
    op.create_table(
        "llm_confs",
        sa.Column("id", sa.String(16), primary_key=True),
        sa.Column("owner", sa.String(120), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("writer_base_url", sa.String(300), nullable=False),
        sa.Column("writer_model", sa.String(120), nullable=False),
        sa.Column("image_base_url", sa.String(300), nullable=True),
        sa.Column("image_model", sa.String(120), nullable=True),
        sa.Column("keys", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_llm_confs_owner", "llm_confs", ["owner"])
    op.add_column("accounts", sa.Column("llm_conf", sa.String(16), nullable=True))
    op.add_column("runs", sa.Column("owner", sa.String(120), nullable=True))
    op.create_index("ix_runs_owner", "runs", ["owner"])


def downgrade() -> None:
    """Drop what upgrade added."""
    op.drop_index("ix_runs_owner", table_name="runs")
    op.drop_column("runs", "owner")
    op.drop_column("accounts", "llm_conf")
    op.drop_index("ix_llm_confs_owner", table_name="llm_confs")
    op.drop_table("llm_confs")
