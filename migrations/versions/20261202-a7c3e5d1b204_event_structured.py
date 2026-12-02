"""event structured data

Revision ID: a7c3e5d1b204
Revises: 6e98a6f31791
Create Date: 2026-12-02 13:00:00

进度事件加两列：kind（AG-UI 事件类型）和 data（结构化事件本体），供运行看板还原状态。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7c3e5d1b204"  # pragma: allowlist secret
down_revision: str | Sequence[str] | None = "6e98a6f31791"  # pragma: allowlist secret
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("events", sa.Column("kind", sa.String(length=20), nullable=True))
    op.add_column("events", sa.Column("data", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("events", "data")
    op.drop_column("events", "kind")
