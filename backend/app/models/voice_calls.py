from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.identity import new_id


class PhoneNumber(Base):
    __tablename__ = "phone_numbers"
    __table_args__ = (CheckConstraint("channels >= 1", name="ck_phone_numbers_channels"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    clinic_id: Mapped[str | None] = mapped_column(ForeignKey("clinics.id"), index=True)
    did: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    channels: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    inbound_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    outbound_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Call(Base):
    __tablename__ = "calls"
    __table_args__ = (
        CheckConstraint("direction IN ('inbound','outbound')", name="ck_calls_direction"),
        CheckConstraint(
            "status IN ('queued','ringing','in_progress','completed','failed',"
            "'no_answer','busy','cancelled')",
            name="ck_calls_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), nullable=False, index=True)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id"), index=True)
    patient_id: Mapped[str | None] = mapped_column(ForeignKey("patients.id"), index=True)
    phone_number_id: Mapped[str | None] = mapped_column(ForeignKey("phone_numbers.id"), index=True)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    call_type: Mapped[str] = mapped_column(String(32), default="new_lead", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    voicelink_call_sid: Mapped[str | None] = mapped_column(String(128), index=True)
    voicelink_stream_sid: Mapped[str | None] = mapped_column(String(128))
    duration_sec: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    recording_key: Mapped[str | None] = mapped_column(String(300))
    transcript_enc: Mapped[str | None] = mapped_column(Text)
    tool_logs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(64))
    emergency_flagged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
