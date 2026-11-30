"""inputs: URL, MQTT and wired inputs become integrations of their own

Revision ID: b2d4f6a8c1e3
Revises: a1c3e5f7b9d2
Create Date: 2026-11-30 06:00:00

"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision: str = "b2d4f6a8c1e3"
down_revision: str | None = "a1c3e5f7b9d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    ("webhook_enabled", "webhook", "url_inputs"),
    ("mqtt_enabled", "mqtt", "mqtt_inputs"),
    ("wired_enabled", "wired", "wired_inputs"),
)


def upgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(UTC)
    for column, source, integration in KINDS:
        # A kind that was on is now its integration, on.
        homes = bind.execute(
            sa.text(f"SELECT home_id FROM input_settings WHERE {column} = :yes"),  # noqa: S608
            {"yes": True},
        ).scalars()
        for home_id in homes:
            taken = bind.execute(
                sa.text(
                    "SELECT 1 FROM home_integrations WHERE home_id = :h AND integration = :i"
                ),
                {"h": home_id, "i": integration},
            ).first()
            if taken is None:
                bind.execute(
                    sa.text(
                        "INSERT INTO home_integrations (id, home_id, integration, enabled, updated_at)"
                        " VALUES (:id, :h, :i, :yes, :now)"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "h": home_id,
                        "i": integration,
                        "yes": True,
                        "now": now,
                    },
                )
        # Its sensor cards carry its integration.
        bind.execute(
            sa.text(
                "UPDATE devices SET integration = :i WHERE integration = 'inputs' AND id IN"
                " (SELECT device_id FROM input_triggers WHERE source = :s)"
            ),
            {"i": integration, "s": source},
        )
    with op.batch_alter_table("input_settings") as batch:
        for column, _, _ in KINDS:
            batch.drop_column(column)


def downgrade() -> None:
    with op.batch_alter_table("input_settings") as batch:
        for column, _, _ in KINDS:
            batch.add_column(
                sa.Column(
                    column, sa.Boolean(), server_default=sa.false(), nullable=False
                )
            )
    op.execute(
        "UPDATE devices SET integration = 'inputs' WHERE integration IN"
        " ('url_inputs', 'mqtt_inputs', 'wired_inputs')"
    )
