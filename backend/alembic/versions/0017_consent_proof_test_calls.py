"""m18 consent proof and dedicated test_call job model

Revision ID: 0017_consent_proof_test_calls
Revises: 0016_m17_audit_remediation
Create Date: 2026-12-16
"""

import sqlalchemy as sa
from alembic import op

revision = "0017_consent_proof_test_calls"
down_revision = "0016_m17_audit_remediation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("call_jobs", "lead_id", existing_type=sa.String(length=36), nullable=True)
    op.alter_column("call_jobs", "patient_id", existing_type=sa.String(length=36), nullable=True)
    op.drop_constraint("ck_call_jobs_type", "call_jobs", type_="check")
    op.create_check_constraint(
        "ck_call_jobs_type",
        "call_jobs",
        "job_type IN ('new_lead','callback','campaign','reminder','delay',"
        "'post_care','review','recall','test_call')",
    )
    op.create_check_constraint(
        "ck_call_jobs_lead_required",
        "call_jobs",
        "job_type = 'test_call' OR (lead_id IS NOT NULL AND patient_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_call_jobs_lead_required", "call_jobs", type_="check")
    op.drop_constraint("ck_call_jobs_type", "call_jobs", type_="check")
    op.create_check_constraint(
        "ck_call_jobs_type",
        "call_jobs",
        "job_type IN ('new_lead','callback','campaign','reminder','delay','post_care','review','recall')",
    )
    op.alter_column("call_jobs", "patient_id", existing_type=sa.String(length=36), nullable=False)
    op.alter_column("call_jobs", "lead_id", existing_type=sa.String(length=36), nullable=False)
