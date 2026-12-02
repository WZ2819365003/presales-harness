"""flow sources inbox

Revision ID: e7b2a1c9d3f5
Revises: c4f1d2e8a9b7
Create Date: 2026-12-04 10:00:00

容器树的来源事件（发件箱）：flow_sources 按序记下业务发出的每条结构化事件，树由它推导、可整棵重建；
flow_states 加 source_seq（已收下的来源事件数）。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7b2a1c9d3f5"  # pragma: allowlist secret
down_revision: str | Sequence[str] | None = "c4f1d2e8a9b7"  # pragma: allowlist secret
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "flow_states",
        sa.Column("source_seq", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "flow_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("flow_id", sa.String(length=80), nullable=False),
        sa.Column("src_seq", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("writer", sa.String(length=64), nullable=True),
        sa.Column("body", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.String(length=12), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("flow_id", "src_seq", name="uq_flow_sources_seq"),
        sa.UniqueConstraint("flow_id", "event_id", name="uq_flow_sources_event"),
    )
    op.create_index("ix_flow_sources_flow_id", "flow_sources", ["flow_id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_flow_sources_flow_id", table_name="flow_sources")
    op.drop_table("flow_sources")
    op.drop_column("flow_states", "source_seq")
