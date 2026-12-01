"""presence (people, automatic Away Mode) and conditions on scenes and schedules

Revision ID: c3e5a7b9d1f4
Revises: b2d4f6a8c1e3
Create Date: 2026-11-30 20:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c3e5a7b9d1f4"
down_revision: str | None = "b2d4f6a8c1e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("scenes", "schedules"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column("conditions", sa.Text(), nullable=False, server_default="[]")
            )
    op.create_table(
        "presence_settings",
        sa.Column(
            "home_id",
            sa.String(36),
            sa.ForeignKey("homes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("auto_away", sa.Boolean(), nullable=False),
        sa.Column("away_minutes", sa.Integer(), nullable=False),
        sa.Column("radius_m", sa.Integer(), nullable=False),
        sa.Column(
            "arrive_scene_id",
            sa.String(36),
            sa.ForeignKey("scenes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "leave_scene_id",
            sa.String(36),
            sa.ForeignKey("scenes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("someone_home", sa.Boolean(), nullable=True),
        sa.Column("set_away", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "people",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "home_id",
            sa.String(36),
            sa.ForeignKey("homes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("phone_ip", sa.String(45), nullable=True),
        sa.Column("phone_mac", sa.String(17), nullable=True),
        sa.Column("mode", sa.String(5), nullable=False),
        sa.Column("app_checkin", sa.Boolean(), nullable=False),
        sa.Column("wifi_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checkin_home", sa.Boolean(), nullable=True),
        sa.Column("checkin_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("home", sa.Boolean(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_people_home_id", "people", ["home_id"])


def downgrade() -> None:
    op.drop_index("ix_people_home_id", table_name="people")
    op.drop_table("people")
    op.drop_table("presence_settings")
    for table in ("schedules", "scenes"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("conditions")
