import json
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.crypto import decrypt_text, encrypt_text, normalize_indian_phone, phone_lookup_hash
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.appointments import Appointment
from app.models.crm import ColumnMapping, ImportJob, Lead, LeadEvent, Note, Patient, Tag
from app.models.voice_calls import Call
from app.services.clinic_import import parse_tabular_with_headers
from app.services.crm import serialize_lead, serialize_patient, upsert_patient_and_lead

router = APIRouter(prefix="/clinic", tags=["crm"])
Db = Annotated[AsyncSession, Depends(get_session)]

LeadStage = Literal[
    "New",
    "Calling",
    "Contacted",
    "Interested",
    "Appointment booked",
    "Visited",
    "Treatment started",
    "Lost",
]
LeadScore = Literal["hot", "warm", "cold"]
ConsentSource = Literal["form", "called_us", "walk_in", "staff_entered"]
CRM_WRITERS = ("clinic_admin", "receptionist")


class LeadCreateBody(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    phone: str = Field(min_length=10, max_length=24)
    city: str | None = Field(default=None, max_length=120)
    specialty: str | None = Field(default=None, max_length=120)
    source: str = Field(default="manual", min_length=1, max_length=64)
    campaign: str | None = Field(default=None, max_length=160)
    score: LeadScore = "warm"
    consent_source: ConsentSource = "staff_entered"
    consent_proof: str | None = Field(default=None, min_length=3, max_length=250)
    consent_at: datetime | None = None
    for_whom: Literal["self", "family"] | None = None
    relation: str | None = Field(default=None, max_length=64)
    patient_age: int | None = Field(default=None, ge=0, le=120)
    notes: str | None = Field(default=None, max_length=2000)


class ConsentUpdateBody(BaseModel):
    consent_source: ConsentSource
    consent_proof: str = Field(min_length=3, max_length=250)
    consent_at: datetime | None = None


class StageBody(BaseModel):
    stage: LeadStage
    lost_reason: str | None = Field(default=None, max_length=250)


class NoteBody(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class TagBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class PatientFlagsBody(BaseModel):
    opted_out: bool | None = None
    dnd: bool | None = None


@router.get("/leads")
async def list_leads(
    identity: CurrentIdentity,
    db: Db,
    stage: str | None = Query(default=None),
    source: str | None = Query(default=None),
    specialty: str | None = Query(default=None),
    score: str | None = Query(default=None),
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    phone: str | None = Query(default=None),
) -> dict:
    clinic = require_clinic(identity)
    stmt = (
        select(Lead, Patient)
        .join(Patient, Lead.patient_id == Patient.id)
        .where(Lead.clinic_id == clinic.id, Patient.clinic_id == clinic.id)
    )
    if stage:
        stmt = stmt.where(Lead.stage == stage)
    if source:
        stmt = stmt.where(Lead.source == source)
    if specialty:
        stmt = stmt.where(Lead.specialty == specialty)
    if score:
        stmt = stmt.where(Lead.score == score)
    if date_from:
        start_dt = datetime.combine(date_from, time.min, tzinfo=UTC)
        stmt = stmt.where(Lead.created_at >= start_dt)
    if date_to:
        end_dt = datetime.combine(date_to, time.max, tzinfo=UTC)
        stmt = stmt.where(Lead.created_at <= end_dt)
    if phone:
        try:
            p_hash = phone_lookup_hash(clinic.id, normalize_indian_phone(phone))
        except ValueError:
            return {"items": []}
        stmt = stmt.where(Patient.phone_hash == p_hash)
    rows = (await db.execute(stmt.order_by(Lead.created_at.desc()).limit(200))).all()
    return {"items": [serialize_lead(lead, patient) for lead, patient in rows]}


@router.post("/leads", status_code=201, dependencies=[Depends(require_csrf)])
async def create_lead(body: LeadCreateBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    if body.consent_at is not None:
        ts = body.consent_at if body.consent_at.tzinfo else body.consent_at.replace(tzinfo=UTC)
        if ts > datetime.now(UTC):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "consent_at cannot be in the future")
    try:
        patient, lead, deduped = await upsert_patient_and_lead(
            db,
            clinic_id=clinic.id,
            actor_user_id=identity.user.id,
            name=body.name,
            phone=body.phone,
            city=body.city,
            specialty=body.specialty,
            source=body.source.strip(),
            campaign=body.campaign,
            score=body.score,
            consent_source=body.consent_source,
            consent_proof=body.consent_proof,
            consent_at=body.consent_at,
            for_whom=body.for_whom,
            relation=body.relation,
            patient_age=body.patient_age,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    await db.commit()
    return {**serialize_lead(lead, patient), "deduped": deduped}


@router.patch("/leads/{lead_id}/consent", dependencies=[Depends(require_csrf)])
async def record_lead_consent(
    lead_id: str, body: ConsentUpdateBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    row = (
        await db.execute(
            select(Lead, Patient)
            .join(Patient, Lead.patient_id == Patient.id)
            .where(Lead.id == lead_id, Lead.clinic_id == clinic.id, Patient.clinic_id == clinic.id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    lead, patient = row
    clean_proof = body.consent_proof.strip()
    if len(clean_proof) < 3:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "consent_proof must be non-empty")
    consent_at = body.consent_at or datetime.now(UTC)
    if consent_at.tzinfo is None:
        consent_at = consent_at.replace(tzinfo=UTC)
    if consent_at > datetime.now(UTC):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "consent_at cannot be in the future")
    lead.consent_source = body.consent_source
    lead.consent_proof = clean_proof[:250]
    lead.consent_at = consent_at
    db.add(
        LeadEvent(
            clinic_id=clinic.id,
            lead_id=lead.id,
            actor_user_id=identity.user.id,
            event_type="consent_recorded",
            detail=f"Source: {lead.consent_source} ({lead.consent_proof})",
        )
    )
    await db.commit()
    return serialize_lead(lead, patient)


@router.get("/leads/{lead_id}")
async def get_lead_detail(lead_id: str, identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    row = (
        await db.execute(
            select(Lead, Patient)
            .join(Patient, Lead.patient_id == Patient.id)
            .where(Lead.id == lead_id, Lead.clinic_id == clinic.id, Patient.clinic_id == clinic.id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    lead, patient = row
    events = (
        await db.execute(
            select(LeadEvent)
            .where(LeadEvent.lead_id == lead.id, LeadEvent.clinic_id == clinic.id)
            .order_by(LeadEvent.created_at.desc())
        )
    ).scalars()
    notes = (
        await db.execute(
            select(Note)
            .where(Note.lead_id == lead.id, Note.clinic_id == clinic.id)
            .order_by(Note.created_at.desc())
        )
    ).scalars()
    tags = (
        await db.execute(
            select(Tag).where(Tag.lead_id == lead.id, Tag.clinic_id == clinic.id).order_by(Tag.name)
        )
    ).scalars()
    return {
        "lead": serialize_lead(lead, patient),
        "patient": serialize_patient(patient),
        "events": [
            {
                "id": e.id,
                "event_type": e.event_type,
                "detail": e.detail,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
        "notes": [
            {
                "id": n.id,
                "content": decrypt_text(n.content_enc),
                "created_at": n.created_at.isoformat(),
            }
            for n in notes
        ],
        "tags": [{"id": t.id, "name": t.name} for t in tags],
    }


@router.patch("/leads/{lead_id}/stage", dependencies=[Depends(require_csrf)])
async def change_lead_stage(
    lead_id: str, body: StageBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    row = (
        await db.execute(
            select(Lead, Patient)
            .join(Patient, Lead.patient_id == Patient.id)
            .where(Lead.id == lead_id, Lead.clinic_id == clinic.id, Patient.clinic_id == clinic.id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    lead, patient = row
    if body.stage == "Lost" and not (body.lost_reason and body.lost_reason.strip()):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "lost_reason is required for Lost stage")
    prev = lead.stage
    lead.stage = body.stage
    lead.lost_reason = body.lost_reason.strip() if body.stage == "Lost" and body.lost_reason else None
    db.add(
        LeadEvent(
            clinic_id=clinic.id,
            lead_id=lead.id,
            actor_user_id=identity.user.id,
            event_type="stage_changed",
            detail=f"{prev} -> {lead.stage}"
            + (f" ({lead.lost_reason})" if lead.lost_reason else ""),
        )
    )
    await db.commit()
    return serialize_lead(lead, patient)


@router.post("/leads/{lead_id}/notes", status_code=201, dependencies=[Depends(require_csrf)])
async def add_lead_note(lead_id: str, body: NoteBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    lead = (
        await db.execute(select(Lead).where(Lead.id == lead_id, Lead.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if lead is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    clean = body.content.strip()
    note = Note(
        clinic_id=clinic.id,
        patient_id=lead.patient_id,
        lead_id=lead.id,
        author_user_id=identity.user.id,
        content_enc=encrypt_text(clean),
    )
    db.add(note)
    db.add(
        LeadEvent(
            clinic_id=clinic.id,
            lead_id=lead.id,
            actor_user_id=identity.user.id,
            event_type="note_added",
            detail="Note added",
        )
    )
    await db.commit()
    return {"id": note.id, "content": clean, "created_at": note.created_at.isoformat()}


@router.post("/leads/{lead_id}/tags", status_code=201, dependencies=[Depends(require_csrf)])
async def add_lead_tag(lead_id: str, body: TagBody, identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    lead = (
        await db.execute(select(Lead).where(Lead.id == lead_id, Lead.clinic_id == clinic.id))
    ).scalar_one_or_none()
    if lead is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    tag = Tag(clinic_id=clinic.id, lead_id=lead.id, name=body.name.strip().lower())
    try:
        db.add(tag)
        db.add(
            LeadEvent(
                clinic_id=clinic.id,
                lead_id=lead.id,
                actor_user_id=identity.user.id,
                event_type="tag_added",
                detail=tag.name,
            )
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Tag already exists") from exc
    return {"id": tag.id, "name": tag.name}


@router.delete(
    "/leads/{lead_id}/tags/{tag_id}", status_code=204, dependencies=[Depends(require_csrf)]
)
async def remove_lead_tag(
    lead_id: str, tag_id: str, identity: CurrentIdentity, db: Db
) -> None:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    tag = (
        await db.execute(
            select(Tag).where(Tag.id == tag_id, Tag.lead_id == lead_id, Tag.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if tag is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found")
    await db.delete(tag)
    await db.commit()


@router.get("/patients/{patient_id}")
async def get_patient_profile(patient_id: str, identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    patient = (
        await db.execute(
            select(Patient).where(Patient.id == patient_id, Patient.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if patient is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")
    leads = (
        await db.execute(
            select(Lead)
            .where(Lead.patient_id == patient.id, Lead.clinic_id == clinic.id)
            .order_by(Lead.created_at.desc())
        )
    ).scalars()
    notes = (
        await db.execute(
            select(Note)
            .where(Note.patient_id == patient.id, Note.clinic_id == clinic.id)
            .order_by(Note.created_at.desc())
        )
    ).scalars()
    appts = (
        await db.execute(
            select(Appointment)
            .where(Appointment.patient_id == patient.id, Appointment.clinic_id == clinic.id)
            .order_by(Appointment.slot_start.desc())
        )
    ).scalars()
    calls = (
        await db.execute(
            select(Call)
            .where(Call.patient_id == patient.id, Call.clinic_id == clinic.id)
            .order_by(Call.created_at.desc())
        )
    ).scalars()
    return {
        "patient": serialize_patient(patient),
        "leads": [serialize_lead(lead, patient) for lead in leads],
        "notes": [
            {
                "id": n.id,
                "content": decrypt_text(n.content_enc),
                "created_at": n.created_at.isoformat(),
            }
            for n in notes
        ],
        "appointments": [
            {
                "id": a.id,
                "doctor_id": a.doctor_id,
                "slot_start": a.slot_start.isoformat(),
                "status": a.status,
                "source": a.source,
            }
            for a in appts
        ],
        "calls": [
            {
                "id": c.id,
                "direction": c.direction,
                "status": c.status,
                "outcome": c.outcome,
                "duration_sec": c.duration_sec,
                "created_at": c.created_at.isoformat(),
            }
            for c in calls
        ],
    }


@router.patch("/patients/{patient_id}", dependencies=[Depends(require_csrf)])
async def update_patient_flags(
    patient_id: str, body: PatientFlagsBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    patient = (
        await db.execute(
            select(Patient).where(Patient.id == patient_id, Patient.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if patient is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")
    if body.opted_out is not None:
        patient.opted_out = body.opted_out
    if body.dnd is not None:
        patient.dnd = body.dnd
    await db.commit()
    return serialize_patient(patient)


@router.post("/patients/{patient_id}/delete-request", dependencies=[Depends(require_csrf)])
async def request_patient_data_deletion(
    patient_id: str, identity: CurrentIdentity, db: Db
) -> dict:
    import hashlib

    from app.core.crypto import encrypt_text
    from app.models.identity import AuditLog
    from app.models.queue import CallJob
    from app.models.voice_calls import Call

    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    patient = (
        await db.execute(
            select(Patient).where(Patient.id == patient_id, Patient.clinic_id == clinic.id)
        )
    ).scalar_one_or_none()
    if patient is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")

    patient.name_enc = encrypt_text("Deleted Patient")
    patient.phone_enc = encrypt_text(f"deleted:{patient.id}")
    patient.phone_hash = hashlib.sha256(f"deleted:{clinic.id}:{patient.id}".encode()).hexdigest()
    patient.city = None
    patient.age = None
    patient.opted_out = True
    patient.dnd = True

    notes = (
        await db.execute(
            select(Note).where(Note.clinic_id == clinic.id, Note.patient_id == patient.id)
        )
    ).scalars()
    for n in notes:
        n.content_enc = encrypt_text("[deleted]")

    calls = (
        await db.execute(
            select(Call).where(Call.clinic_id == clinic.id, Call.patient_id == patient.id)
        )
    ).scalars()
    from app.models.platform_api import OutboundWebhookDelivery
    from app.models.queue import ClinicTask, DoctorAlert

    call_ids: list[str] = []
    for c in calls:
        call_ids.append(c.id)
        c.transcript_enc = None
        c.summary_enc = None
        c.tool_logs_enc = None
        c.extracted_enc = None
        c.tool_logs = []
        c.extracted = {}
        c.recording_key = None

    leads = (
        await db.execute(
            select(Lead).where(Lead.clinic_id == clinic.id, Lead.patient_id == patient.id)
        )
    ).scalars()
    for ld in leads:
        ld.for_whom = None
        ld.relation = None
        ld.patient_age = None
        ld.custom_fields = {}

    tasks = (
        await db.execute(
            select(ClinicTask).where(
                ClinicTask.clinic_id == clinic.id, ClinicTask.patient_id == patient.id
            )
        )
    ).scalars()
    for t in tasks:
        t.details = "[deleted]"

    alerts = (
        await db.execute(
            select(DoctorAlert).where(
                DoctorAlert.clinic_id == clinic.id, DoctorAlert.patient_id == patient.id
            )
        )
    ).scalars()
    for a in alerts:
        a.message = "[deleted]"

    import json as _json

    from cryptography.fernet import InvalidToken

    from app.core.crypto import decrypt_text

    deliveries = (
        await db.execute(
            select(OutboundWebhookDelivery).where(
                OutboundWebhookDelivery.clinic_id == clinic.id,
            )
        )
    ).scalars()

    for d in deliveries:
        data = (d.payload_json or {}).get("data") or {}
        if d.payload_enc and not data:
            try:
                data = (_json.loads(decrypt_text(d.payload_enc)) or {}).get("data") or {}
            except (ValueError, InvalidToken):
                data = {}
        if data.get("patient_id") == patient.id or data.get("call_id") in call_ids:
            if d.status == "pending":
                d.status = "failed"
            d.payload_json = {}
            d.payload_enc = None
            d.last_error = "dpdp_delete_request"

    jobs = (
        await db.execute(
            select(CallJob).where(
                CallJob.clinic_id == clinic.id,
                CallJob.patient_id == patient.id,
                CallJob.status.in_(("pending", "paused")),
            )
        )
    ).scalars()
    for j in jobs:
        j.status = "cancelled"
        j.last_error = "dpdp_delete_request"

    db.add(
        AuditLog(
            clinic_id=clinic.id,
            actor_user_id=identity.user.id,
            action="patient_delete_request",
            target_id=patient.id,
        )
    )
    await db.commit()
    return {"patient_id": patient.id, "status": "anonymized"}


async def _read_upload_limited(file: UploadFile, max_bytes: int = 2 * 1024 * 1024) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Upload exceeds 2 MB limit"
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/leads/import/preview", dependencies=[Depends(require_csrf)])
async def preview_lead_import(
    identity: CurrentIdentity,
    db: Db,
    file: Annotated[UploadFile, File()],
) -> dict:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    raw = await _read_upload_limited(file)
    try:
        headers, rows = parse_tabular_with_headers(file.filename or "", raw)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    saved = (
        await db.execute(
            select(ColumnMapping).where(
                ColumnMapping.clinic_id == clinic.id, ColumnMapping.name == "default"
            )
        )
    ).scalar_one_or_none()
    return {
        "filename": file.filename or "upload",
        "headers": headers,
        "preview_rows": [r.data for r in rows[:10]],
        "total_rows": len(rows),
        "saved_mapping": saved.mapping_json if saved else {},
    }


@router.post("/leads/import/run", dependencies=[Depends(require_csrf)])
async def run_lead_import(
    identity: CurrentIdentity,
    db: Db,
    file: Annotated[UploadFile, File()],
    mapping_json: Annotated[str, Form()],
    save_mapping: Annotated[bool, Form()] = True,
    add_to_calling_queue: Annotated[bool, Form()] = False,
) -> dict:
    require_role(identity, *CRM_WRITERS)
    clinic = require_clinic(identity)
    try:
        mapping = json.loads(mapping_json)
        if not isinstance(mapping, dict):
            raise TypeError("Mapping must be an object")
    except (json.JSONDecodeError, TypeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid mapping_json") from exc

    raw = await _read_upload_limited(file)
    try:
        _, rows = parse_tabular_with_headers(file.filename or "", raw)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    if save_mapping:
        existing_map = (
            await db.execute(
                select(ColumnMapping).where(
                    ColumnMapping.clinic_id == clinic.id, ColumnMapping.name == "default"
                )
            )
        ).scalar_one_or_none()
        if existing_map is None:
            db.add(ColumnMapping(clinic_id=clinic.id, name="default", mapping_json=mapping))
        else:
            existing_map.mapping_json = mapping

    seen_phones: set[str] = set()
    created_count = 0
    rejected: list[dict] = []
    known_fields = {"name", "phone", "city", "specialty", "campaign", "notes", "consent_proof"}

    for row in rows:
        d = row.data
        mapped = {
            target: d.get(col, "").strip()
            for target, col in mapping.items()
            if isinstance(col, str) and col
        }
        phone_raw = mapped.get("phone", "")
        name_raw = mapped.get("name", "")
        if not name_raw:
            rejected.append({"row": row.row_number, "reason": "Missing name"})
            continue
        try:
            e164 = normalize_indian_phone(phone_raw)
        except ValueError as exc:
            rejected.append({"row": row.row_number, "reason": str(exc)})
            continue
        if e164 in seen_phones:
            rejected.append({"row": row.row_number, "reason": "Duplicate phone in upload"})
            continue
        seen_phones.add(e164)
        allowed_custom = {"preferred_language", "city_area", "lead_source_detail"}
        extra_cols = {
            k: v
            for k, v in d.items()
            if k not in {col for tgt, col in mapping.items() if tgt in known_fields} and v
        }
        custom = {k: v for k, v in extra_cols.items() if k in allowed_custom}
        sensitive_extra = {k: v for k, v in extra_cols.items() if k not in allowed_custom}
        combined_notes = mapped.get("notes") or ""
        if sensitive_extra:
            extra_str = "; ".join(f"{k}: {v}" for k, v in sensitive_extra.items())
            combined_notes = f"{combined_notes}\n{extra_str}".strip() if combined_notes else extra_str
        row_proof = (mapped.get("consent_proof") or "").strip() or None
        try:
            await upsert_patient_and_lead(
                db,
                clinic_id=clinic.id,
                actor_user_id=identity.user.id,
                name=name_raw,
                phone=e164,
                city=mapped.get("city") or None,
                specialty=mapped.get("specialty") or None,
                campaign=mapped.get("campaign") or None,
                notes=combined_notes or None,
                source="excel_import",
                consent_source="form",
                consent_proof=row_proof,
                custom_fields=custom,
                queued_for_call=bool(add_to_calling_queue and row_proof),
            )
            created_count += 1
        except ValueError as exc:
            rejected.append({"row": row.row_number, "reason": str(exc)})

    job = ImportJob(
        clinic_id=clinic.id,
        created_by_user_id=identity.user.id,
        filename=file.filename or "upload",
        status="completed",
        total_rows=len(rows),
        created_count=created_count,
        rejected_count=len(rejected),
        rejected_rows=rejected[:100],
        queued_for_call=add_to_calling_queue,
    )
    db.add(job)
    await db.commit()
    return {
        "job_id": job.id,
        "status": job.status,
        "total_rows": job.total_rows,
        "created_count": job.created_count,
        "rejected_count": job.rejected_count,
        "rejected_rows": job.rejected_rows,
        "queued_for_call": job.queued_for_call,
    }


@router.get("/import-jobs")
async def list_import_jobs(identity: CurrentIdentity, db: Db) -> dict:
    clinic = require_clinic(identity)
    rows = (
        await db.execute(
            select(ImportJob)
            .where(ImportJob.clinic_id == clinic.id)
            .order_by(ImportJob.created_at.desc())
            .limit(50)
        )
    ).scalars()
    return {
        "items": [
            {
                "id": j.id,
                "filename": j.filename,
                "status": j.status,
                "total_rows": j.total_rows,
                "created_count": j.created_count,
                "rejected_count": j.rejected_count,
                "queued_for_call": j.queued_for_call,
                "created_at": j.created_at.isoformat(),
            }
            for j in rows
        ]
    }
