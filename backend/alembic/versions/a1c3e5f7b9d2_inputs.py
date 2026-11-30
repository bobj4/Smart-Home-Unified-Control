"""inputs: alarm relays and other inputs that run scenes, alert and show as sensors

Revision ID: a1c3e5f7b9d2
Revises: f8b0d2e4a6c7
Create Date: 2026-11-30 05:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a1c3e5f7b9d2"
down_revision: str | None = "f8b0d2e4a6c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "input_settings",
        sa.Column(
            "home_id",
            sa.String(36),
            sa.ForeignKey("homes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("webhook_enabled", sa.Boolean(), nullable=False),
        sa.Column("mqtt_enabled", sa.Boolean(), nullable=False),
        sa.Column("wired_enabled", sa.Boolean(), nullable=False),
        sa.Column("mqtt_host", sa.String(255), nullable=True),
        sa.Column("mqtt_port", sa.Integer(), nullable=False),
        sa.Column("mqtt_username", sa.String(255), nullable=True),
        sa.Column("mqtt_tls", sa.Boolean(), nullable=False),
        sa.Column("wired_chip", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "input_triggers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "home_id",
            sa.String(36),
            sa.ForeignKey("homes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=True, unique=True),
        sa.Column("topic", sa.String(255), nullable=True),
        sa.Column("on_payload", sa.String(64), nullable=False),
        sa.Column("off_payload", sa.String(64), nullable=False),
        sa.Column("line", sa.Integer(), nullable=True),
        sa.Column("active_low", sa.Boolean(), nullable=False),
        sa.Column(
            "on_scene_id",
            sa.String(36),
            sa.ForeignKey("scenes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "off_scene_id",
            sa.String(36),
            sa.ForeignKey("scenes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("alert", sa.Boolean(), nullable=False),
        sa.Column(
            "device_id",
            sa.String(36),
            sa.ForeignKey("devices.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("triggered", sa.Boolean(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_input_triggers_home_id", "input_triggers", ["home_id"])


def downgrade() -> None:
    op.drop_index("ix_input_triggers_home_id", table_name="input_triggers")
    op.drop_table("input_triggers")
    op.drop_table("input_settings")
