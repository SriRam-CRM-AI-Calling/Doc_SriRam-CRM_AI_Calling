import json
import time
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from app.core.crypto import decrypt_text, encrypt_text
from app.models.clinic_setup import FAQ, Branch, ClinicSettings, Doctor, DoctorSchedule, Service
from app.models.crm import Lead, LeadEvent, Note
from app.models.voice_calls import Call
from app.services.appointments import (
    ConflictError,
    NotFoundError,
    book_appointment,
    cancel_appointment,
    find_slots,
    reschedule_appointment,
)
from app.services.templates import default_clinic_settings
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

TOOL_DEFINITIONS: list[dict] = [
    {"name": "get_clinic_info", "parameters": {"type": "object", "properties": {"topic": {"type": "string"}}, "required": ["topic"]}},
    {"name": "get_doctor_info", "parameters": {"type": "object", "properties": {"specialty_or_name": {"type": "string"}}, "required": ["specialty_or_name"]}},
    {"name": "get_service_fee", "parameters": {"type": "object", "properties": {"service": {"type": "string"}}, "required": ["service"]}},
    {"name": "find_slots", "parameters": {"type": "object", "properties": {"doctor": {"type": "string"}, "date_pref": {"type": "string"}}, "required": ["doctor"]}},
    {"name": "book_appointment", "parameters": {"type": "object", "properties": {"doctor_id": {"type": "string"}, "slot_start": {"type": "string"}, "for_whom": {"type": "string"}, "relation": {"type": "string"}, "patient_age": {"type": "integer"}}, "required": ["doctor_id", "slot_start"]}},
    {"name": "reschedule_or_cancel", "parameters": {"type": "object", "properties": {"appointment_id": {"type": "string"}, "action": {"type": "string"}, "new_slot_start": {"type": "string"}}, "required": ["appointment_id", "action"]}},
    {"name": "save_patient_details", "parameters": {"type": "object", "properties": {"problem": {"type": "string"}, "since_when": {"type": "string"}, "previous_treatment": {"type": "string"}, "for_whom": {"type": "string"}, "relation": {"type": "string"}, "patient_age": {"type": "integer"}, "budget": {"type": "string"}, "timeline": {"type": "string"}}}},
    {"name": "schedule_callback", "parameters": {"type": "object", "properties": {"when": {"type": "string"}, "reason": {"type": "string"}}, "required": ["when"]}},
    {"name": "send_whatsapp", "parameters": {"type": "object", "properties": {"message_type": {"type": "string"}}, "required": ["message_type"]}},
    {"name": "transfer_to_human", "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}},
    {"name": "flag_emergency", "parameters": {"type": "object", "properties": {"symptom": {"type": "string"}}, "required": ["symptom"]}},
    {"name": "end_call", "parameters": {"type": "object", "properties": {"outcome": {"type": "string"}}, "required": ["outcome"]}},
]


class _StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _TopicArgs(_StrictArgs):
    topic: str = Field(min_length=1, max_length=120)


class _DoctorArgs(_StrictArgs):
    specialty_or_name: str = Field(min_length=1, max_length=120)


class _ServiceArgs(_StrictArgs):
    service: str = Field(min_length=1, max_length=120)


class _FindSlotsArgs(_StrictArgs):
    doctor: str = Field(min_length=1, max_length=120)
    date_pref: str = Field(default="", max_length=20)


class _BookArgs(_StrictArgs):
    doctor_id: str = Field(min_length=1, max_length=64)
    slot_start: str = Field(min_length=10, max_length=40)
    for_whom: str | None = Field(default=None, max_length=32)
    relation: str | None = Field(default=None, max_length=64)
    patient_age: int | None = Field(default=None, ge=0, le=130)


class _RescheduleCancelArgs(_StrictArgs):
    appointment_id: str = Field(min_length=1, max_length=64)
    action: Literal["reschedule", "cancel"]
    new_slot_start: str | None = Field(default=None, max_length=40)


class _SaveDetailsArgs(_StrictArgs):
    for_whom: str | None = Field(default=None, max_length=32)
    relation: str | None = Field(default=None, max_length=64)
    patient_age: int | None = Field(default=None, ge=0, le=130)
    problem: str | None = Field(default=None, max_length=300)
    since_when: str | None = Field(default=None, max_length=120)
    previous_treatment: str | None = Field(default=None, max_length=300)
    budget: str | None = Field(default=None, max_length=120)
    timeline: str | None = Field(default=None, max_length=120)


class _CallbackArgs(_StrictArgs):
    when: str = Field(min_length=1, max_length=80)
    reason: str = Field(default="", max_length=250)


class _SendWhatsAppArgs(_StrictArgs):
    message_type: str = Field(min_length=1, max_length=40)


class _TransferArgs(_StrictArgs):
    reason: str = Field(min_length=1, max_length=250)


class _EmergencyArgs(_StrictArgs):
    symptom: str = Field(min_length=1, max_length=250)


class _EndCallArgs(_StrictArgs):
    outcome: str = Field(min_length=1, max_length=64)


TOOL_ARG_SCHEMAS: dict[str, type[BaseModel]] = {
    "get_clinic_info": _TopicArgs,
    "get_doctor_info": _DoctorArgs,
    "get_service_fee": _ServiceArgs,
    "find_slots": _FindSlotsArgs,
    "book_appointment": _BookArgs,
    "reschedule_or_cancel": _RescheduleCancelArgs,
    "save_patient_details": _SaveDetailsArgs,
    "schedule_callback": _CallbackArgs,
    "send_whatsapp": _SendWhatsAppArgs,
    "transfer_to_human": _TransferArgs,
    "flag_emergency": _EmergencyArgs,
    "end_call": _EndCallArgs,
}


class HealthcareToolExecutor:
    def __init__(
        self,
        db: AsyncSession,
        *,
        clinic_id: str,
        call_id: str | None = None,
        lead_id: str | None = None,
        patient_id: str | None = None,
    ) -> None:
        self.db = db
        self.clinic_id = clinic_id
        self.call_id = call_id
        self.lead_id = lead_id
        self.patient_id = patient_id

    async def execute(self, name: str, args: dict) -> dict:
        started = time.perf_counter()
        handler = getattr(self, f"_tool_{name}", None)
        schema = TOOL_ARG_SCHEMAS.get(name)
        if handler is None:
            result = {"found": False, "error": f"Unknown tool: {name}"}
        elif not isinstance(args, dict):
            result = {"found": False, "error": "Invalid tool arguments: expected object"}
        elif schema is not None:
            try:
                validated = schema.model_validate(args)
                result = await handler(**validated.model_dump())
            except ValidationError as exc:
                result = {"found": False, "error": f"Invalid tool arguments: {exc.errors()[0]['msg']}"}
        else:
            result = await handler(**args)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if self.call_id:
            call = await self.db.get(Call, self.call_id)
            if call is not None and call.clinic_id == self.clinic_id:
                logs: list = []
                if call.tool_logs_enc:
                    logs = json.loads(decrypt_text(call.tool_logs_enc))
                elif call.tool_logs:
                    logs = list(call.tool_logs)
                logs.append({"tool": name, "args": args, "result": result, "ms": elapsed_ms})
                call.tool_logs_enc = encrypt_text(json.dumps(logs))
                call.tool_logs = []
        return result

    async def _settings(self) -> dict:
        row = (
            await self.db.execute(
                select(ClinicSettings)
                .where(ClinicSettings.clinic_id == self.clinic_id)
                .order_by(ClinicSettings.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return row.settings_json if row else default_clinic_settings()

    async def _tool_get_clinic_info(self, topic: str) -> dict:
        q = topic.strip().lower()
        branches = list((await self.db.execute(select(Branch).where(Branch.clinic_id == self.clinic_id, Branch.active.is_(True)))).scalars())
        faqs = list((await self.db.execute(select(FAQ).where(FAQ.clinic_id == self.clinic_id))).scalars())
        cfg = await self._settings()
        matched_faqs = [{"question": f.question, "answer": f.answer} for f in faqs if q in f.question.lower() or q in f.answer.lower()]
        if not branches and not matched_faqs and q not in ("timing", "address", "location", "map"):
            return {"found": False}
        return {
            "found": True,
            "branches": [{"name": b.name, "address": b.address, "phone": b.phone} for b in branches],
            "map_link": cfg.get("map_link") or "",
            "window": f"{cfg.get('calling_window_start', '09:00')}-{cfg.get('calling_window_end', '20:00')}",
            "faqs": matched_faqs[:3],
        }

    async def _tool_get_doctor_info(self, specialty_or_name: str) -> dict:
        q = specialty_or_name.strip().lower()
        pattern = f"%{q}%"
        matched = list(
            (
                await self.db.execute(
                    select(Doctor)
                    .where(
                        Doctor.clinic_id == self.clinic_id,
                        Doctor.active.is_(True),
                        or_(Doctor.name.ilike(pattern), Doctor.specialty.ilike(pattern)),
                    )
                    .order_by(Doctor.name)
                    .limit(5)
                )
            ).scalars()
        )
        if not matched:
            return {"found": False}
        doc_ids = [d.id for d in matched]
        sched_rows = list(
            (
                await self.db.execute(
                    select(DoctorSchedule).where(
                        DoctorSchedule.clinic_id == self.clinic_id,
                        DoctorSchedule.doctor_id.in_(doc_ids),
                    )
                )
            ).scalars()
        )
        weekdays_by_doc: dict[str, set[int]] = {}
        for s in sched_rows:
            weekdays_by_doc.setdefault(s.doctor_id, set()).add(s.weekday)
        out = [
            {
                "id": d.id,
                "name": d.name,
                "specialty": d.specialty,
                "qualification": d.qualification,
                "weekdays": sorted(weekdays_by_doc.get(d.id, set())),
            }
            for d in matched
        ]
        return {"found": True, "doctors": out}

    async def _tool_get_service_fee(self, service: str) -> dict:
        q = service.strip().lower()
        svcs = list((await self.db.execute(select(Service).where(Service.clinic_id == self.clinic_id, Service.active.is_(True)))).scalars())
        matched = [s for s in svcs if q in s.name.lower() or q in s.specialty.lower()]
        if not matched:
            return {"found": False}
        return {
            "found": True,
            "services": [{"name": s.name, "specialty": s.specialty, "fee_min_paise": s.fee_min, "fee_max_paise": s.fee_max} for s in matched[:5]],
        }

    async def _tool_find_slots(self, doctor: str, date_pref: str = "") -> dict:
        q = doctor.strip().lower()
        docs = list((await self.db.execute(select(Doctor).where(Doctor.clinic_id == self.clinic_id, Doctor.active.is_(True)))).scalars())
        target = next((d for d in docs if d.id == doctor or q in d.name.lower() or q in d.specialty.lower()), None)
        if target is None:
            return {"found": False}
        start_d = date.fromisoformat(date_pref) if date_pref and len(date_pref) == 10 else date.today()
        slots = await find_slots(self.db, clinic_id=self.clinic_id, doctor_id=target.id, date_from=start_d, date_to=start_d + timedelta(days=3))
        if not slots:
            return {"found": False}
        return {"found": True, "doctor_id": target.id, "doctor_name": target.name, "slots": slots[:4]}

    async def _tool_book_appointment(
        self, doctor_id: str, slot_start: str, for_whom: str | None = None, relation: str | None = None, patient_age: int | None = None
    ) -> dict:
        if not self.patient_id:
            return {"found": False, "error": "No patient context"}
        if self.lead_id and (for_whom or relation or patient_age is not None):
            await self._tool_save_patient_details(for_whom=for_whom, relation=relation, patient_age=patient_age)
        try:
            appt = await book_appointment(
                self.db,
                clinic_id=self.clinic_id,
                actor_user_id=None,
                doctor_id=doctor_id,
                patient_id=self.patient_id,
                slot_start=datetime.fromisoformat(slot_start),
                source="ai_call",
                lead_id=self.lead_id,
            )
        except (NotFoundError, ConflictError, ValueError) as exc:
            return {"found": False, "error": str(exc)}
        return {"found": True, "appointment_id": appt.id, "slot_start": appt.slot_start.isoformat(), "status": appt.status}

    async def _tool_reschedule_or_cancel(self, appointment_id: str, action: str, new_slot_start: str | None = None) -> dict:
        try:
            if action == "cancel":
                appt = await cancel_appointment(self.db, clinic_id=self.clinic_id, appointment_id=appointment_id)
            elif action == "reschedule" and new_slot_start:
                appt = await reschedule_appointment(self.db, clinic_id=self.clinic_id, appointment_id=appointment_id, new_slot_start=datetime.fromisoformat(new_slot_start))
            else:
                return {"found": False, "error": "Invalid action"}
        except (NotFoundError, ConflictError, ValueError) as exc:
            return {"found": False, "error": str(exc)}
        return {"found": True, "appointment_id": appt.id, "status": appt.status}

    async def _tool_save_patient_details(self, **fields) -> dict:
        if not self.lead_id:
            return {"found": False}
        lead = (await self.db.execute(select(Lead).where(Lead.id == self.lead_id, Lead.clinic_id == self.clinic_id))).scalar_one_or_none()
        if lead is None:
            return {"found": False}
        if fields.get("for_whom"):
            lead.for_whom = str(fields["for_whom"])[:32]
        if fields.get("relation"):
            lead.relation = str(fields["relation"])[:64]
        if fields.get("patient_age") is not None:
            lead.patient_age = int(fields["patient_age"])
        extra = {k: v for k, v in fields.items() if k not in ("for_whom", "relation", "patient_age") and v is not None}
        if extra and self.patient_id:
            self.db.add(Note(clinic_id=self.clinic_id, patient_id=self.patient_id, lead_id=lead.id, content_enc=encrypt_text(str(extra))))
        return {"found": True, "saved": True}

    async def _tool_schedule_callback(self, when: str, reason: str = "") -> dict:
        if self.lead_id:
            self.db.add(LeadEvent(clinic_id=self.clinic_id, lead_id=self.lead_id, event_type="callback_scheduled", detail=f"{when} ({reason})"))
        return {"found": True, "scheduled_for": when, "reason": reason}

    async def _tool_send_whatsapp(self, message_type: str) -> dict:
        if not self.call_id or not self.patient_id:
            return {"found": False, "sent": False, "reason": "no_verified_call_context"}
        from app.services.whatsapp import TYPES, dispatch_one, enqueue_template
        from sqlalchemy.ext.asyncio import async_sessionmaker

        if message_type not in TYPES:
            return {"found": False, "sent": False, "reason": "invalid_message_type"}
        from app.models.whatsapp import WhatsAppConfig
        configured = (await self.db.execute(select(WhatsAppConfig.id).where(
            WhatsAppConfig.clinic_id == self.clinic_id, WhatsAppConfig.active.is_(True)
        ))).scalar_one_or_none()
        if configured is None:
            return {"found": False, "sent": False, "reason": "whatsapp_unavailable"}
        sessions = async_sessionmaker(self.db.bind, expire_on_commit=False)
        async with sessions() as session:
            appointment_id = None
            if message_type == "appointment_confirmation":
                from app.models.appointments import Appointment

                appointment_id = (await session.execute(
                    select(Appointment.id).where(
                        Appointment.clinic_id == self.clinic_id,
                        Appointment.patient_id == self.patient_id,
                        Appointment.lead_id == self.lead_id,
                        Appointment.status.in_(("booked", "confirmed", "rescheduled")),
                    ).order_by(Appointment.created_at.desc()).limit(1)
                )).scalar_one_or_none()
                if appointment_id is None:
                    return {"found": False, "sent": False, "reason": "appointment_missing"}
            row = await enqueue_template(
                session, clinic_id=self.clinic_id, patient_id=self.patient_id,
                lead_id=self.lead_id, message_type=message_type,
                idempotency_key=f"ai:{self.call_id}:{message_type}", appointment_id=appointment_id,
            )
            if row is None:
                return {"found": False, "sent": False, "reason": "whatsapp_unavailable"}
            await session.commit()
            result = await dispatch_one(session, row.id, clinic_id=self.clinic_id)
            return {"found": result["sent"], **result}
    async def _tool_transfer_to_human(self, reason: str) -> dict:
        cfg = await self._settings()
        if self.lead_id:
            self.db.add(LeadEvent(clinic_id=self.clinic_id, lead_id=self.lead_id, event_type="transfer_requested", detail=reason))
        return {
            "found": True,
            "transfer_requested": True,
            "verified": False,  # Mark as UNVERIFIED until tested live per blueprint.
            "transfer_number": cfg.get("transfer_number") or "",
            "fallback": "callback_task",
        }

    async def _tool_flag_emergency(self, symptom: str) -> dict:
        cfg = await self._settings()
        emergency_num = cfg.get("emergency_number") or "112"
        if self.call_id:
            call = await self.db.get(Call, self.call_id)
            if call is not None and call.clinic_id == self.clinic_id:
                call.emergency_flagged = True
        if self.lead_id:
            self.db.add(LeadEvent(clinic_id=self.clinic_id, lead_id=self.lead_id, event_type="emergency_flagged", detail=symptom))
        return {
            "found": True,
            "emergency": True,
            "emergency_number": emergency_num,
            "duty_doctor_number": cfg.get("duty_doctor_number") or "",
            "instruction": f"Please call {emergency_num} immediately.",
        }

    async def _tool_end_call(self, outcome: str) -> dict:
        if self.call_id:
            call = await self.db.get(Call, self.call_id)
            if call is not None and call.clinic_id == self.clinic_id:
                call.outcome = outcome
                call.status = "completed"
                call.ended_at = datetime.now(UTC)
        return {"found": True, "ended": True, "outcome": outcome}





