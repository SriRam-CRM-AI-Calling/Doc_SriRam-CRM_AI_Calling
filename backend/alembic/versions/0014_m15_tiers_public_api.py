"""m15 tiers public api webhooks sheets

Revision ID: 0014_m15_tiers_public_api
Revises: 0013_m14_wallet_billing
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0014_m15_tiers_public_api"
down_revision = "0013_m14_wallet_billing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "clinics",
        sa.Column("tier_preset", sa.String(length=32), nullable=False, server_default="full_crm"),
    )
    op.add_column(
        "clinics",
        sa.Column("feature_flags", sa.JSON(), nullable=False, server_default="{}"),
    )

    op.create_table(
        "api_keys",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("clinic_id", sa.String(length=36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_api_keys_clinic_id", "api_keys", ["clinic_id"])
    op.create_index("ix_api_keys_key_hash", "api_keys", ["key_hash"], unique=True)

    op.create_table(
        "outbound_webhooks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("clinic_id", sa.String(length=36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False),
        sa.Column("events", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_outbound_webhooks_clinic_id", "outbound_webhooks", ["clinic_id"])

    op.create_table(
        "outbound_webhook_deliveries",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("clinic_id", sa.String(length=36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column(
            "webhook_id",
            sa.String(length=36),
            sa.ForeignKey("outbound_webhooks.id"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_error", sa.String(length=250), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending','delivered','failed')",
            name="ck_outbound_deliveries_status",
        ),
    )
    op.create_index(
        "ix_outbound_webhook_deliveries_clinic_id",
        "outbound_webhook_deliveries",
        ["clinic_id"],
    )

    op.create_table(
        "sheet_configs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("clinic_id", sa.String(length=36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("spreadsheet_id", sa.String(length=160), nullable=False),
        sa.Column("sheet_name", sa.String(length=80), nullable=False, server_default="Calls"),
        sa.Column("service_account_enc", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_sheet_configs_clinic_id", "sheet_configs", ["clinic_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_sheet_configs_clinic_id", table_name="sheet_configs")
    op.drop_table("sheet_configs")
    op.drop_index("ix_outbound_webhook_deliveries_clinic_id", table_name="outbound_webhook_deliveries")
    op.drop_table("outbound_webhook_deliveries")
    op.drop_index("ix_outbound_webhooks_clinic_id", table_name="outbound_webhooks")
    op.drop_table("outbound_webhooks")
    op.drop_index("ix_api_keys_key_hash", table_name="api_keys")
    op.drop_index("ix_api_keys_clinic_id", table_name="api_keys")
    op.drop_table("api_keys")
    op.drop_column("clinics", "feature_flags")
    op.drop_column("clinics", "tier_preset")
