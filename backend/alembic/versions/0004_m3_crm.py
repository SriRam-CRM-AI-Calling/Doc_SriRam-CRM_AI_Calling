"""Add M3 patient, lead, CRM, and import tables.

Revision ID: 0004_m3_crm
Revises: 0003_m2_clinic_setup
"""

import sqlalchemy as sa
from alembic import op

revision = "0004_m3_crm"
down_revision = "0003_m2_clinic_setup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patients",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("name_enc", sa.Text(), nullable=False),
        sa.Column("phone_enc", sa.Text(), nullable=False),
        sa.Column("phone_hash", sa.String(length=64), nullable=False),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("age", sa.Integer(), nullable=True),
        sa.Column("opted_out", sa.Boolean(), nullable=False),
        sa.Column("dnd", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("clinic_id", "phone_hash", name="uq_patients_clinic_phone_hash"),
    )
    op.create_index(op.f("ix_patients_clinic_id"), "patients", ["clinic_id"])
    op.create_index(op.f("ix_patients_phone_hash"), "patients", ["phone_hash"])

    op.create_table(
        "leads",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("patient_id", sa.String(length=36), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("campaign", sa.String(length=160), nullable=True),
        sa.Column("ad_id", sa.String(length=120), nullable=True),
        sa.Column("specialty", sa.String(length=120), nullable=True),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("lost_reason", sa.String(length=250), nullable=True),
        sa.Column("score", sa.String(length=16), nullable=False),
        sa.Column("consent_source", sa.String(length=32), nullable=False),
        sa.Column(
            "consent_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("for_whom", sa.String(length=32), nullable=True),
        sa.Column("relation", sa.String(length=64), nullable=True),
        sa.Column("patient_age", sa.Integer(), nullable=True),
        sa.Column("custom_fields", sa.JSON(), nullable=False),
        sa.Column("queued_for_call", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "stage IN ('New','Calling','Contacted','Interested','Appointment booked',"
            "'Visited','Treatment started','Lost')",
            name="ck_leads_stage",
        ),
        sa.CheckConstraint("score IN ('hot','warm','cold')", name="ck_leads_score"),
        sa.CheckConstraint(
            "consent_source IN ('form','called_us','walk_in','staff_entered')",
            name="ck_leads_consent_source",
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_leads_clinic_id"), "leads", ["clinic_id"])
    op.create_index(op.f("ix_leads_patient_id"), "leads", ["patient_id"])

    op.create_table(
        "lead_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("lead_id", sa.String(length=36), nullable=False),
        sa.Column("actor_user_id", sa.String(length=36), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["leads.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_lead_events_clinic_id"), "lead_events", ["clinic_id"])
    op.create_index(op.f("ix_lead_events_lead_id"), "lead_events", ["lead_id"])

    op.create_table(
        "tags",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("lead_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["leads.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lead_id", "name", name="uq_tags_lead_name"),
    )
    op.create_index(op.f("ix_tags_clinic_id"), "tags", ["clinic_id"])
    op.create_index(op.f("ix_tags_lead_id"), "tags", ["lead_id"])

    op.create_table(
        "notes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("patient_id", sa.String(length=36), nullable=False),
        sa.Column("lead_id", sa.String(length=36), nullable=True),
        sa.Column("author_user_id", sa.String(length=36), nullable=True),
        sa.Column("content_enc", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["author_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["leads.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_notes_clinic_id"), "notes", ["clinic_id"])
    op.create_index(op.f("ix_notes_lead_id"), "notes", ["lead_id"])
    op.create_index(op.f("ix_notes_patient_id"), "notes", ["patient_id"])

    op.create_table(
        "column_mappings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("mapping_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("clinic_id", "name", name="uq_column_mappings_clinic_name"),
    )
    op.create_index(op.f("ix_column_mappings_clinic_id"), "column_mappings", ["clinic_id"])

    op.create_table(
        "import_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("created_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False),
        sa.Column("created_count", sa.Integer(), nullable=False),
        sa.Column("rejected_count", sa.Integer(), nullable=False),
        sa.Column("rejected_rows", sa.JSON(), nullable=False),
        sa.Column("queued_for_call", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_import_jobs_clinic_id"), "import_jobs", ["clinic_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_import_jobs_clinic_id"), table_name="import_jobs")
    op.drop_table("import_jobs")
    op.drop_index(op.f("ix_column_mappings_clinic_id"), table_name="column_mappings")
    op.drop_table("column_mappings")
    op.drop_index(op.f("ix_notes_patient_id"), table_name="notes")
    op.drop_index(op.f("ix_notes_lead_id"), table_name="notes")
    op.drop_index(op.f("ix_notes_clinic_id"), table_name="notes")
    op.drop_table("notes")
    op.drop_index(op.f("ix_tags_lead_id"), table_name="tags")
    op.drop_index(op.f("ix_tags_clinic_id"), table_name="tags")
    op.drop_table("tags")
    op.drop_index(op.f("ix_lead_events_lead_id"), table_name="lead_events")
    op.drop_index(op.f("ix_lead_events_clinic_id"), table_name="lead_events")
    op.drop_table("lead_events")
    op.drop_index(op.f("ix_leads_patient_id"), table_name="leads")
    op.drop_index(op.f("ix_leads_clinic_id"), table_name="leads")
    op.drop_table("leads")
    op.drop_index(op.f("ix_patients_phone_hash"), table_name="patients")
    op.drop_index(op.f("ix_patients_clinic_id"), table_name="patients")
    op.drop_table("patients")
