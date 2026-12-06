"""Login accounts, auth tokens and web-configured API keys."""

import sqlalchemy as sa
from alembic import op

revision = "c5e7a9b1d3f4"  # pragma: allowlist secret
down_revision = "b4d6f8a0c2e3"  # pragma: allowlist secret
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create accounts, auth_tokens, app_secrets."""
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(120), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(200), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "auth_tokens",
        sa.Column("token_sha256", sa.String(64), primary_key=True),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("label", sa.String(80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_auth_tokens_account_id", "auth_tokens", ["account_id"])
    op.create_table(
        "app_secrets",
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(120), nullable=True),
    )


def downgrade() -> None:
    """Drop the three tables."""
    op.drop_table("app_secrets")
    op.drop_index("ix_auth_tokens_account_id", table_name="auth_tokens")
    op.drop_table("auth_tokens")
    op.drop_table("accounts")
