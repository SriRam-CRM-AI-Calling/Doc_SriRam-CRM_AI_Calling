"""m17 audit remediation: lead consent_proof, webhook payload_enc, replay events

Revision ID: 0016_m17_audit_remediation
Revises: 0015_m16_security_remediation
Create Date: 2026-12-15
"""

import json

import sqlalchemy as sa
from alembic import op
from app.core.crypto import encrypt_text

revision = "0016_m17_audit_remediation"
down_revision = "0015_m16_security_remediation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("leads", sa.Column("consent_proof", sa.String(length=250), nullable=True))
    op.add_column(
        "outbound_webhook_deliveries", sa.Column("payload_enc", sa.Text(), nullable=True)
    )

    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, event_type, payload_json FROM outbound_webhook_deliveries")
    ).fetchall()
    for delivery_id, event_type, payload_json in rows:
        if not payload_json:
            continue
        data = payload_json.get("data") if isinstance(payload_json, dict) else {}
        minimal = {"event": event_type, "data": {}}
        if isinstance(data, dict):
            minimal["data"] = {
                k: data[k]
                for k in ("patient_id", "call_id", "appointment_id")
                if k in data and data[k] is not None
            }
        conn.execute(
            sa.text(
                "UPDATE outbound_webhook_deliveries "
                "SET payload_enc = :enc, payload_json = :minimal WHERE id = :id"
            ),
            {
                "enc": encrypt_text(json.dumps(payload_json)),
                "minimal": json.dumps(minimal),
                "id": delivery_id,
            },
        )

    op.create_table(
        "webhook_replay_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("event_key", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "event_key", name="uq_webhook_replay_provider_key"),
    )
    op.create_index(
        op.f("ix_webhook_replay_events_expires_at"),
        "webhook_replay_events",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_webhook_replay_events_expires_at"), table_name="webhook_replay_events")
    op.drop_table("webhook_replay_events")
    op.drop_column("outbound_webhook_deliveries", "payload_enc")
    op.drop_column("leads", "consent_proof")
