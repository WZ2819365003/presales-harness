"""flow tree ledger

Revision ID: c4f1d2e8a9b7
Revises: a7c3e5d1b204
Create Date: 2026-12-03 10:00:00

容器树的权威状态和事件：flow_states（每棵树一行）、flow_events（按 seq 连续编号的快照与增量）。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4f1d2e8a9b7"  # pragma: allowlist secret
down_revision: str | Sequence[str] | None = "a7c3e5d1b204"  # pragma: allowlist secret
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "flow_states",
        sa.Column("flow_id", sa.String(length=80), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "flow_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("flow_id", sa.String(length=80), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("body", sa.JSON(), nullable=False),
        sa.Column("source_key", sa.String(length=120), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("flow_id", "seq", name="uq_flow_events_seq"),
        sa.UniqueConstraint("flow_id", "source_key", name="uq_flow_events_source"),
    )
    op.create_index("ix_flow_events_flow_id", "flow_events", ["flow_id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_flow_events_flow_id", table_name="flow_events")
    op.drop_table("flow_events")
    op.drop_table("flow_states")
