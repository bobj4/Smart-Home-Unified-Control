"""home AI: API keys for AI agents, each home's rules, approvals

Revision ID: e5a7c9d1f3b6
Revises: d4f6b8c0e2a5
Create Date: 2026-12-16 09:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5a7c9d1f3b6"
down_revision: str | None = "d4f6b8c0e2a5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_keys",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "home_id",
            sa.String(36),
            sa.ForeignKey("homes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("prefix", sa.String(12), nullable=False),
        sa.Column("secret_hash", sa.String(64), nullable=False),
        sa.Column(
            "can_control", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("devices", sa.Text(), nullable=True),
        sa.Column("networks", sa.Text(), nullable=False),
        sa.Column("public_key", sa.String(64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_ip", sa.String(45), nullable=True),
    )
    op.create_index("ix_ai_keys_home_id", "ai_keys", ["home_id"])
    op.create_index("ix_ai_keys_prefix", "ai_keys", ["prefix"], unique=True)
    op.create_table(
        "ai_settings",
        sa.Column(
            "home_id",
            sa.String(36),
            sa.ForeignKey("homes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("rules", sa.Text(), nullable=False),
        sa.Column("approval_minutes", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("rate_per_minute", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("mcp", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("rest", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.create_table(
        "ai_approvals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "home_id",
            sa.String(36),
            sa.ForeignKey("homes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "key_id",
            sa.String(36),
            sa.ForeignKey("ai_keys.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("key_name", sa.String(60), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("target_id", sa.String(36), nullable=True),
        sa.Column("command", sa.String(50), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("summary", sa.String(200), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_by",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("result", sa.Text(), nullable=True),
    )
    op.create_index("ix_ai_approvals_home_id", "ai_approvals", ["home_id"])


def downgrade() -> None:
    op.drop_index("ix_ai_approvals_home_id", table_name="ai_approvals")
    op.drop_table("ai_approvals")
    op.drop_table("ai_settings")
    op.drop_index("ix_ai_keys_prefix", table_name="ai_keys")
    op.drop_index("ix_ai_keys_home_id", table_name="ai_keys")
    op.drop_table("ai_keys")
