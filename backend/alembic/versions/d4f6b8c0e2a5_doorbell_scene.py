"""doorbell scene: When a doorbell rings, run a scene (Schedules and Scenes)

Revision ID: d4f6b8c0e2a5
Revises: c3e5a7b9d1f4
Create Date: 2026-11-30 22:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d4f6b8c0e2a5"
down_revision: str | None = "c3e5a7b9d1f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("schedule_settings") as batch:
        batch.add_column(sa.Column("doorbell_scene_id", sa.String(36), nullable=True))
        batch.create_foreign_key(
            "fk_schedule_settings_doorbell_scene",
            "scenes",
            ["doorbell_scene_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("schedule_settings") as batch:
        batch.drop_constraint("fk_schedule_settings_doorbell_scene", type_="foreignkey")
        batch.drop_column("doorbell_scene_id")
