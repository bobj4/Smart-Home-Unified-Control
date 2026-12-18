"""AI agents: rules for each device command, the cameras they may see

Revision ID: f6b8d0e2a4c7
Revises: e5a7c9d1f3b6
Create Date: 2026-12-18 10:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f6b8d0e2a4c7"
down_revision: str | None = "e5a7c9d1f3b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("ai_settings") as batch:
        batch.add_column(
            sa.Column("command_rules", sa.Text(), nullable=False, server_default="{}")
        )
        batch.add_column(sa.Column("cameras", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("ai_settings") as batch:
        batch.drop_column("cameras")
        batch.drop_column("command_rules")
