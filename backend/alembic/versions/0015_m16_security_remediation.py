"""m16 security remediation: encrypt tool_logs/extracted and add call_job idempotency_key

Revision ID: 0015_m16_security_remediation
Revises: 0014_m15_tiers_public_api
Create Date: 2026-12-15
"""

import json

import sqlalchemy as sa
from alembic import op
from app.core.crypto import encrypt_text

revision = "0015_m16_security_remediation"
down_revision = "0014_m15_tiers_public_api"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("calls", sa.Column("tool_logs_enc", sa.Text(), nullable=True))
    op.add_column("calls", sa.Column("extracted_enc", sa.Text(), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, tool_logs, extracted FROM calls")).fetchall()
    for call_id, tool_logs, extracted in rows:
        updates = {}
        if tool_logs:
            updates["tool_logs_enc"] = encrypt_text(json.dumps(tool_logs))
            updates["tool_logs"] = "[]"
        if extracted:
            updates["extracted_enc"] = encrypt_text(json.dumps(extracted))
            updates["extracted"] = "{}"
        if updates:
            conn.execute(
                sa.text(
                    "UPDATE calls SET "
                    + ", ".join(f"{k} = :{k}" for k in updates)
                    + " WHERE id = :id"
                ),
                {**updates, "id": call_id},
            )

    op.add_column(
        "call_jobs",
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
    )
    op.create_index(
        "uq_call_jobs_clinic_idem",
        "call_jobs",
        ["clinic_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_call_jobs_clinic_idem", table_name="call_jobs")
    op.drop_column("call_jobs", "idempotency_key")
    op.drop_column("calls", "extracted_enc")
    op.drop_column("calls", "tool_logs_enc")
