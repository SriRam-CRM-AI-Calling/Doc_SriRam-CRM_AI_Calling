from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.identity import new_id

ACTIVE_APPOINTMENT_STATUSES = ("booked", "confirmed", "rescheduled")


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(
            "status IN ('booked','confirmed','rescheduled','cancelled','no_show','visited')",
            name="ck_appointments_status",
        ),
        CheckConstraint(
            "source IN ('ai_call','staff','walk_in')",
            name="ck_appointments_source",
        ),
        Index(
            "uq_active_doctor_slot",
            "clinic_id",
            "doctor_id",
            "slot_start",
            unique=True,
            sqlite_where=text("status IN ('booked','confirmed','rescheduled')"),
            postgresql_where=text("status IN ('booked','confirmed','rescheduled')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), nullable=False, index=True)
    doctor_id: Mapped[str] = mapped_column(ForeignKey("doctors.id"), nullable=False, index=True)
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id"))
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id"), index=True)
    service_id: Mapped[str | None] = mapped_column(ForeignKey("services.id"), index=True)
    slot_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    slot_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="booked", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="staff", nullable=False)
    visited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
