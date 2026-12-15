"""m14 wallet and billing

Revision ID: 0013_m14_wallet_billing
Revises: 0012_m13_automation_flows
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_m14_wallet_billing"
down_revision = "0012_m13_automation_flows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "price_plans",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("per_second_paise", sa.Integer(), nullable=False, server_default="15"),
        sa.Column("whatsapp_paise", sa.Integer(), nullable=False, server_default="100"),
        sa.Column(
            "provider_cost_per_second_paise", sa.Integer(), nullable=False, server_default="6"
        ),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "wallets",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "clinic_id",
            sa.String(length=36),
            sa.ForeignKey("clinics.id"),
            nullable=False,
        ),
        sa.Column(
            "price_plan_id", sa.String(length=36), sa.ForeignKey("price_plans.id"), nullable=True
        ),
        sa.Column("balance_paise", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "low_balance_threshold_paise", sa.Integer(), nullable=False, server_default="50000"
        ),
        sa.Column("low_balance_alerted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_wallets_clinic_id", "wallets", ["clinic_id"], unique=True)

    op.create_table(
        "wallet_ledger",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("clinic_id", sa.String(length=36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("wallet_id", sa.String(length=36), sa.ForeignKey("wallets.id"), nullable=False),
        sa.Column("entry_type", sa.String(length=24), nullable=False),
        sa.Column("amount_paise", sa.Integer(), nullable=False),
        sa.Column("balance_after_paise", sa.Integer(), nullable=False),
        sa.Column("call_id", sa.String(length=36), sa.ForeignKey("calls.id"), nullable=True),
        sa.Column("idempotency_key", sa.String(length=120), nullable=False),
        sa.Column("note", sa.String(length=250), nullable=True),
        sa.Column("created_by_user_id", sa.String(length=36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "entry_type IN ('credit','debit','adjustment')",
            name="ck_wallet_ledger_type",
        ),
        sa.UniqueConstraint("clinic_id", "idempotency_key", name="uq_wallet_ledger_clinic_idem"),
    )
    op.create_index("ix_wallet_ledger_clinic_id", "wallet_ledger", ["clinic_id"])
    op.create_index("ix_wallet_ledger_wallet_id", "wallet_ledger", ["wallet_id"])

    op.add_column("calls", sa.Column("billed_paise", sa.Integer(), nullable=False, server_default="0"))
    op.add_column(
        "calls", sa.Column("provider_cost_paise", sa.Integer(), nullable=False, server_default="0")
    )


def downgrade() -> None:
    op.drop_column("calls", "provider_cost_paise")
    op.drop_column("calls", "billed_paise")
    op.drop_index("ix_wallet_ledger_wallet_id", table_name="wallet_ledger")
    op.drop_index("ix_wallet_ledger_clinic_id", table_name="wallet_ledger")
    op.drop_table("wallet_ledger")
    op.drop_index("ix_wallets_clinic_id", table_name="wallets")
    op.drop_table("wallets")
    op.drop_table("price_plans")
