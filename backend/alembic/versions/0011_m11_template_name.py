"""Align the template table name with the M11 blueprint.

Revision ID: 0011_m11_template_name
Revises: 0010_m11_whatsapp
"""

from alembic import op

revision = "0011_m11_template_name"
down_revision = "0010_m11_whatsapp"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.rename_table("whatsapp_templates", "message_templates")
    op.execute("ALTER INDEX ix_whatsapp_templates_clinic_id RENAME TO ix_message_templates_clinic_id")


def downgrade() -> None:
    op.execute("ALTER INDEX ix_message_templates_clinic_id RENAME TO ix_whatsapp_templates_clinic_id")
    op.rename_table("message_templates", "whatsapp_templates")
