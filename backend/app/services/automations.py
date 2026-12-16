from datetime import UTC, date, datetime, time, timedelta

from app.models.appointments import ACTIVE_APPOINTMENT_STATUSES, Appointment
from app.models.clinic_setup import ClinicSettings, Doctor, Service
from app.models.crm import Lead, LeadEvent, Patient
from app.models.identity import Clinic
from app.models.queue import CallJob, Campaign, ClinicTask, DoctorAlert
from app.services.appointments import IST
from app.services.templates import default_clinic_settings
from app.services.whatsapp import enqueue_template
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

RED_FLAG_KEYWORDS = ("bleed", "chest pain", "breath", "faint", "unconscious", "severe", "stroke")


async def _clinic_cfg(db: AsyncSession, clinic_id: str) -> dict:
    row = (
        await db.execute(
            select(ClinicSettings)
            .where(ClinicSettings.clinic_id == clinic_id)
            .order_by(ClinicSettings.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return row.settings_json if row else default_clinic_settings()


VERIFIED_CONSENT_SOURCES = ("form", "called_us", "walk_in", "staff_entered")


async def _ensure_lead_id(
    db: AsyncSession, *, clinic_id: str, patient_id: str, lead_id: str | None
) -> str | None:
    if lead_id:
        lead = (
            await db.execute(
                select(Lead).where(
                    Lead.id == lead_id,
                    Lead.clinic_id == clinic_id,
                    Lead.patient_id == patient_id,
                    Lead.consent_source.in_(VERIFIED_CONSENT_SOURCES),
                    Lead.consent_at.is_not(None),
                    Lead.consent_proof.is_not(None),
                    Lead.consent_proof != "",
                )
            )
        ).scalar_one_or_none()
        if lead is not None:
            return lead.id
    existing = (
        await db.execute(
            select(Lead)
            .where(
                Lead.clinic_id == clinic_id,
                Lead.patient_id == patient_id,
                Lead.consent_source.in_(VERIFIED_CONSENT_SOURCES),
                Lead.consent_at.is_not(None),
                Lead.consent_proof.is_not(None),
                Lead.consent_proof != "",
            )
            .order_by(Lead.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing.id
    task_exists = (
        await db.execute(
            select(ClinicTask.id).where(
                ClinicTask.clinic_id == clinic_id,
                ClinicTask.patient_id == patient_id,
                ClinicTask.task_type == "follow_up",
                ClinicTask.status == "open",
            )
        )
    ).scalar_one_or_none()
    if task_exists is None:
        db.add(
            ClinicTask(
                clinic_id=clinic_id,
                patient_id=patient_id,
                task_type="follow_up",
                title="Verify consent before automated outreach",
                details="Patient has no verified messaging/calling consent on record.",
                status="open",
                assigned_role="receptionist",
            )
        )
    return None


async def _has_job(db: AsyncSession, *, clinic_id: str, appointment_id: str, job_type: str) -> bool:
    hit = (
        await db.execute(
            select(CallJob.id).where(
                CallJob.clinic_id == clinic_id,
                CallJob.appointment_id == appointment_id,
                CallJob.job_type == job_type,
            )
        )
    ).scalar_one_or_none()
    return hit is not None


async def schedule_due_reminders(db: AsyncSession, *, now_utc: datetime | None = None) -> int:
    now = now_utc or datetime.now(UTC)
    clinics = list((await db.execute(select(Clinic).where(Clinic.enabled.is_(True)))).scalars())
    created = 0
    for clinic in clinics:
        cfg = await _clinic_cfg(db, clinic.id)
        if not cfg.get("reminder_enabled", True):
            continue
        hours = int(cfg.get("reminder_hours_before", 3))
        horizon = now + timedelta(hours=hours)
        appts = list(
            (
                await db.execute(
                    select(Appointment).where(
                        Appointment.clinic_id == clinic.id,
                        Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES),
                        Appointment.slot_start > now,
                        Appointment.slot_start <= horizon,
                    )
                )
            ).scalars()
        )
        for appt in appts:
            if await _has_job(db, clinic_id=clinic.id, appointment_id=appt.id, job_type="reminder"):
                continue
            lead_id = await _ensure_lead_id(
                db, clinic_id=clinic.id, patient_id=appt.patient_id, lead_id=appt.lead_id
            )
            if lead_id is None:
                continue
            db.add(
                CallJob(
                    clinic_id=clinic.id,
                    appointment_id=appt.id,
                    lead_id=lead_id,
                    patient_id=appt.patient_id,
                    job_type="reminder",
                    run_after=now,
                    payload_json={"slot_start": appt.slot_start.isoformat()},
                )
            )
            created += 1
    return created


async def broadcast_doctor_delay(
    db: AsyncSession,
    *,
    clinic_id: str,
    doctor_id: str,
    delay_minutes: int,
    for_date: date | None = None,
    now_utc: datetime | None = None,
) -> dict:
    now = now_utc or datetime.now(UTC)
    doctor = (
        await db.execute(select(Doctor).where(Doctor.id == doctor_id, Doctor.clinic_id == clinic_id))
    ).scalar_one_or_none()
    if doctor is None:
        raise LookupError("Doctor not found")
    cfg = await _clinic_cfg(db, clinic_id)
    if not cfg.get("delay_enabled", True):
        raise ValueError("Delay broadcast flow is disabled for this clinic")

    target_date = for_date or now.astimezone(IST).date()
    day_start = datetime.combine(target_date, time.min, tzinfo=IST).astimezone(UTC)
    day_end = datetime.combine(target_date + timedelta(days=1), time.min, tzinfo=IST).astimezone(UTC)
    wait_min = int(cfg.get("delay_whatsapp_wait_minutes", 10))

    appts = list(
        (
            await db.execute(
                select(Appointment)
                .where(
                    Appointment.clinic_id == clinic_id,
                    Appointment.doctor_id == doctor_id,
                    Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES),
                    Appointment.slot_start >= max(now, day_start),
                    Appointment.slot_start < day_end,
                )
                .order_by(Appointment.slot_start)
            )
        ).scalars()
    )
    items: list[dict] = []
    for appt in appts:
        lead_id = await _ensure_lead_id(
            db, clinic_id=clinic_id, patient_id=appt.patient_id, lead_id=appt.lead_id
        )
        if lead_id is None:
            continue
        slot_utc = appt.slot_start if appt.slot_start.tzinfo else appt.slot_start.replace(tzinfo=UTC)
        suggested_utc = slot_utc + timedelta(minutes=delay_minutes)
        wa_msg = await enqueue_template(
            db,
            clinic_id=clinic_id,
            patient_id=appt.patient_id,
            lead_id=lead_id,
            message_type="delay_notice",
            idempotency_key=f"delay:{appt.id}:{delay_minutes}:{int(now.timestamp())}",
            appointment_id=appt.id,
        )
        job = CallJob(
            clinic_id=clinic_id,
            appointment_id=appt.id,
            lead_id=lead_id,
            patient_id=appt.patient_id,
            job_type="delay",
            run_after=now + timedelta(minutes=wait_min),
            payload_json={
                "doctor_id": doctor_id,
                "doctor_name": doctor.name,
                "delay_minutes": delay_minutes,
                "new_suggested_time": suggested_utc.astimezone(IST).strftime("%I:%M %p IST"),
                "whatsapp_message_id": wa_msg.id if wa_msg else None,
            },
        )
        db.add(job)
        await db.flush()
        items.append(
            {
                "appointment_id": appt.id,
                "patient_id": appt.patient_id,
                "new_suggested_time": suggested_utc.isoformat(),
                "whatsapp_message_id": wa_msg.id if wa_msg else None,
                "call_job_id": job.id,
            }
        )
    return {"doctor_id": doctor_id, "delay_minutes": delay_minutes, "count": len(items), "items": items}


def _resolve_lead_for_appt(
    db: AsyncSession,
    *,
    clinic_id: str,
    appt_row: Appointment,
    lead_by_id: dict[str, Lead],
    latest_lead_by_patient: dict[str, str],
    open_consent_tasks: set[str],
) -> str | None:
    if appt_row.lead_id and appt_row.lead_id in lead_by_id:
        cand = lead_by_id[appt_row.lead_id]
        if cand.patient_id == appt_row.patient_id:
            return cand.id
    if appt_row.patient_id in latest_lead_by_patient:
        return latest_lead_by_patient[appt_row.patient_id]
    if appt_row.patient_id not in open_consent_tasks:
        open_consent_tasks.add(appt_row.patient_id)
        db.add(
            ClinicTask(
                clinic_id=clinic_id,
                patient_id=appt_row.patient_id,
                task_type="follow_up",
                title="Verify consent before automated outreach",
                details="Patient has no verified messaging/calling consent on record.",
                status="open",
                assigned_role="receptionist",
            )
        )
    return None


async def schedule_visit_followups(db: AsyncSession, *, now_utc: datetime | None = None) -> int:
    now = now_utc or datetime.now(UTC)
    recent_cutoff = now - timedelta(days=7)
    clinics = list((await db.execute(select(Clinic).where(Clinic.enabled.is_(True)))).scalars())
    created = 0
    batch_size = 100
    for clinic in clinics:
        cfg = await _clinic_cfg(db, clinic.id)
        review_on = bool(cfg.get("review_enabled", True))
        post_care_on = bool(cfg.get("post_care_enabled", True))
        review_hours = int(cfg.get("review_hours_after", 2))
        if not review_on and not post_care_on:
            continue

        last_visited_at: datetime | None = None
        last_id: str = ""
        while True:
            stmt = select(Appointment).where(
                Appointment.clinic_id == clinic.id,
                Appointment.status == "visited",
                Appointment.visited_at.is_not(None),
                Appointment.visited_at >= recent_cutoff,
            )
            if last_visited_at is not None:
                stmt = stmt.where(
                    or_(
                        Appointment.visited_at > last_visited_at,
                        (Appointment.visited_at == last_visited_at) & (Appointment.id > last_id),
                    )
                )
            appts = list(
                (
                    await db.execute(
                        stmt.order_by(Appointment.visited_at.asc(), Appointment.id.asc()).limit(
                            batch_size
                        )
                    )
                ).scalars()
            )
            if not appts:
                break

            last_visited_at = appts[-1].visited_at
            last_id = appts[-1].id

            appt_ids = [a.id for a in appts]
            existing_jobs = set(
                (
                    await db.execute(
                        select(CallJob.appointment_id, CallJob.job_type).where(
                            CallJob.clinic_id == clinic.id,
                            CallJob.appointment_id.in_(appt_ids),
                            CallJob.job_type.in_(("review", "post_care")),
                        )
                    )
                ).all()
            )

            svc_ids = {a.service_id for a in appts if a.service_id}
            services_by_id: dict[str, Service] = {}
            if svc_ids and post_care_on:
                svc_rows = list(
                    (
                        await db.execute(
                            select(Service).where(
                                Service.clinic_id == clinic.id, Service.id.in_(svc_ids)
                            )
                        )
                    ).scalars()
                )
                services_by_id = {s.id: s for s in svc_rows}

            patient_ids = {a.patient_id for a in appts}
            verified_leads = list(
                (
                    await db.execute(
                        select(Lead)
                        .where(
                            Lead.clinic_id == clinic.id,
                            Lead.patient_id.in_(patient_ids),
                            Lead.consent_source.in_(VERIFIED_CONSENT_SOURCES),
                            Lead.consent_at.is_not(None),
                            Lead.consent_proof.is_not(None),
                            Lead.consent_proof != "",
                        )
                        .order_by(Lead.created_at.desc())
                    )
                ).scalars()
            )
            lead_by_id = {ld.id: ld for ld in verified_leads}
            latest_lead_by_patient: dict[str, str] = {}
            for ld in verified_leads:
                latest_lead_by_patient.setdefault(ld.patient_id, ld.id)

            open_consent_tasks = set(
                (
                    await db.execute(
                        select(ClinicTask.patient_id).where(
                            ClinicTask.clinic_id == clinic.id,
                            ClinicTask.patient_id.in_(patient_ids),
                            ClinicTask.task_type == "follow_up",
                            ClinicTask.status == "open",
                        )
                    )
                ).scalars()
            )

            for appt in appts:
                visited_at = (
                    appt.visited_at
                    if appt.visited_at.tzinfo
                    else appt.visited_at.replace(tzinfo=UTC)
                )
                if review_on and (appt.id, "review") not in existing_jobs:
                    lead_id = _resolve_lead_for_appt(
                        db,
                        clinic_id=clinic.id,
                        appt_row=appt,
                        lead_by_id=lead_by_id,
                        latest_lead_by_patient=latest_lead_by_patient,
                        open_consent_tasks=open_consent_tasks,
                    )
                    if lead_id is not None:
                        db.add(
                            CallJob(
                                clinic_id=clinic.id,
                                appointment_id=appt.id,
                                lead_id=lead_id,
                                patient_id=appt.patient_id,
                                job_type="review",
                                run_after=visited_at + timedelta(hours=review_hours),
                            )
                        )
                        existing_jobs.add((appt.id, "review"))
                        created += 1

                if (
                    post_care_on
                    and appt.service_id
                    and (appt.id, "post_care") not in existing_jobs
                ):
                    svc = services_by_id.get(appt.service_id)
                    if svc and svc.post_care_after_hours:
                        lead_id = _resolve_lead_for_appt(
                            db,
                            clinic_id=clinic.id,
                            appt_row=appt,
                            lead_by_id=lead_by_id,
                            latest_lead_by_patient=latest_lead_by_patient,
                            open_consent_tasks=open_consent_tasks,
                        )
                        if lead_id is not None:
                            db.add(
                                CallJob(
                                    clinic_id=clinic.id,
                                    appointment_id=appt.id,
                                    lead_id=lead_id,
                                    patient_id=appt.patient_id,
                                    job_type="post_care",
                                    run_after=visited_at + timedelta(hours=svc.post_care_after_hours),
                                    payload_json={"service_id": svc.id, "service_name": svc.name},
                                )
                            )
                            existing_jobs.add((appt.id, "post_care"))
                            created += 1
    return created


async def handle_post_care_checkin(
    db: AsyncSession,
    *,
    clinic_id: str,
    patient_id: str,
    pain_score: int,
    fever: bool = False,
    bleeding: bool = False,
    medicine_taken: bool = True,
    notes: str = "",
    appointment_id: str | None = None,
    call_id: str | None = None,
) -> dict:
    cfg = await _clinic_cfg(db, clinic_id)
    notes_lower = notes.lower()
    red_flag = (
        pain_score > 7
        or bleeding
        or any(word in notes_lower for word in RED_FLAG_KEYWORDS)
    )
    alert_id = None
    task_id = None
    if red_flag:
        duty_num = cfg.get("duty_doctor_number") or ""
        summary = (
            f"URGENT post-care flag: pain={pain_score}/10, fever={fever}, "
            f"bleeding={bleeding}, medicine_taken={medicine_taken}. {notes}"
        ).strip()
        alert = DoctorAlert(
            clinic_id=clinic_id,
            patient_id=patient_id,
            appointment_id=appointment_id,
            call_id=call_id,
            duty_doctor_number=duty_num or None,
            channel="whatsapp_and_sms_alert",
            severity="urgent",
            message=summary,
            status="queued",
        )
        task = ClinicTask(
            clinic_id=clinic_id,
            patient_id=patient_id,
            appointment_id=appointment_id,
            call_id=call_id,
            task_type="post_care_urgent",
            title=f"Urgent post-care check-in (pain {pain_score}/10)",
            details=summary,
            status="open",
            assigned_role="doctor",
        )
        db.add(alert)
        db.add(task)
        await db.flush()
        alert_id = alert.id
        task_id = task.id
    return {
        "urgent": red_flag,
        "alert_id": alert_id,
        "task_id": task_id,
        "pain_score": pain_score,
        "fever": fever,
        "bleeding": bleeding,
        "medicine_taken": medicine_taken,
    }


async def handle_review_rating(
    db: AsyncSession,
    *,
    clinic_id: str,
    patient_id: str,
    rating: int,
    feedback: str = "",
    appointment_id: str | None = None,
    call_id: str | None = None,
) -> dict:
    cfg = await _clinic_cfg(db, clinic_id)
    lead_id = await _ensure_lead_id(
        db, clinic_id=clinic_id, patient_id=patient_id, lead_id=None
    )
    if rating >= 4:
        wa = (
            await enqueue_template(
                db,
                clinic_id=clinic_id,
                patient_id=patient_id,
                lead_id=lead_id,
                message_type="review_request",
                idempotency_key=f"review:{clinic_id}:{patient_id}:{appointment_id or call_id or rating}",
                appointment_id=appointment_id,
            )
            if lead_id is not None
            else None
        )
        return {
            "action": "whatsapp_review_link",
            "rating": rating,
            "review_link": cfg.get("review_link", ""),
            "whatsapp_message_id": wa.id if wa else None,
            "task_id": None,
        }

    task = ClinicTask(
        clinic_id=clinic_id,
        patient_id=patient_id,
        appointment_id=appointment_id,
        call_id=call_id,
        task_type="review_complaint",
        title=f"Low review rating ({rating}/5)",
        details=feedback or "Patient reported dissatisfaction during review call.",
        status="open",
        assigned_role="clinic_admin",
    )
    db.add(task)
    await db.flush()
    return {
        "action": "private_complaint_task",
        "rating": rating,
        "whatsapp_message_id": None,
        "task_id": task.id,
    }


async def create_recall_campaign(
    db: AsyncSession,
    *,
    clinic_id: str,
    name: str,
    inactive_days: int = 180,
    service_id: str | None = None,
    specialty: str | None = None,
    now_utc: datetime | None = None,
) -> dict:
    now = now_utc or datetime.now(UTC)
    cfg = await _clinic_cfg(db, clinic_id)
    if not cfg.get("recall_enabled", True):
        raise ValueError("Recall flow is disabled for this clinic")

    cutoff = now - timedelta(days=inactive_days)
    last_visits = (
        await db.execute(
            select(
                Appointment.patient_id,
                func.max(Appointment.slot_start).label("last_visit"),
            )
            .where(Appointment.clinic_id == clinic_id, Appointment.status == "visited")
            .group_by(Appointment.patient_id)
        )
    ).all()

    eligible_patient_ids = []
    for patient_id, last_visit in last_visits:
        if last_visit is None:
            continue
        lv_utc = last_visit if last_visit.tzinfo else last_visit.replace(tzinfo=UTC)
        if lv_utc > cutoff:
            continue
        if service_id:
            matched = (
                await db.execute(
                    select(Appointment.id).where(
                        Appointment.clinic_id == clinic_id,
                        Appointment.patient_id == patient_id,
                        Appointment.service_id == service_id,
                        Appointment.status == "visited",
                    )
                )
            ).scalar_one_or_none()
            if matched is None:
                continue
        eligible_patient_ids.append(patient_id)

    campaign = Campaign(
        clinic_id=clinic_id,
        name=name.strip(),
        filter_json={
            "call_type": "recall",
            "inactive_days": inactive_days,
            "service_id": service_id,
            "specialty": specialty,
        },
        status="running",
        total_count=len(eligible_patient_ids),
    )
    db.add(campaign)
    await db.flush()

    for pid in eligible_patient_ids:
        patient = await db.get(Patient, pid)
        if patient is None or patient.opted_out or patient.dnd:
            continue
        lead_id = await _ensure_lead_id(db, clinic_id=clinic_id, patient_id=pid, lead_id=None)
        if lead_id is None:
            continue
        db.add(
            CallJob(
                clinic_id=clinic_id,
                campaign_id=campaign.id,
                lead_id=lead_id,
                patient_id=pid,
                job_type="recall",
                run_after=now,
                payload_json={"campaign_id": campaign.id, "specialty": specialty},
            )
        )
        db.add(
            LeadEvent(
                clinic_id=clinic_id,
                lead_id=lead_id,
                event_type="recall_queued",
                detail=f"Recall campaign: {campaign.name}",
            )
        )
    return {
        "campaign_id": campaign.id,
        "name": campaign.name,
        "total_count": len(eligible_patient_ids),
    }
