import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.core.crypto import decrypt_text, encrypt_text
from app.models.crm import Lead, LeadEvent, Patient
from app.models.voice_calls import Call, Callback
from app.services.queue_compliance import add_to_dnd
from app.services.voice_calls import load_call_transcript
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

CallOutcome = Literal[
    "booked",
    "interested",
    "callback",
    "not_interested",
    "wrong_number",
    "emergency",
    "no_answer",
]
LeadScore = Literal["hot", "warm", "cold"]


class ExtractedFields(BaseModel):
    problem: str | None = None
    since_when: str | None = None
    previous_treatment: str | None = None
    for_whom: str | None = None
    relation: str | None = None
    patient_age: int | None = None
    budget: str | None = None
    timeline: str | None = None
    objections: str | None = None
    sentiment: Literal["positive", "neutral", "negative"] = "neutral"


class PostCallAnalysis(BaseModel):
    summary: str = Field(min_length=3, max_length=1000)
    extracted: ExtractedFields = Field(default_factory=ExtractedFields)
    outcome: CallOutcome
    lead_score: LeadScore
    score_reason: str = Field(min_length=2, max_length=250)
    callback_due_minutes: int | None = None
    callback_reason: str | None = None


def analyze_transcript(
    transcript: list[dict],
    tool_logs: list[dict],
    emergency_flagged: bool = False,
) -> PostCallAnalysis:
    """Deterministic structured post-call analyzer (pluggable with Gemini/CDM in prod)."""
    user_text = " ".join(
        str(t.get("text", "")) for t in transcript if t.get("speaker") in ("patient", "user", "caller")
    ).strip()
    lower = user_text.lower()
    tool_names = [str(entry.get("tool", "")) for entry in tool_logs]

    extracted = ExtractedFields()
    for entry in tool_logs:
        args = entry.get("args") or {}
        if entry.get("tool") == "save_patient_details":
            extracted.problem = args.get("problem") or extracted.problem
            extracted.since_when = args.get("since_when") or extracted.since_when
            extracted.previous_treatment = args.get("previous_treatment") or extracted.previous_treatment
            extracted.for_whom = args.get("for_whom") or extracted.for_whom
            extracted.relation = args.get("relation") or extracted.relation
            extracted.patient_age = args.get("patient_age") if args.get("patient_age") is not None else extracted.patient_age
            extracted.budget = args.get("budget") or extracted.budget
            extracted.timeline = args.get("timeline") or extracted.timeline

    callback_reason = None
    for entry in tool_logs:
        if entry.get("tool") == "schedule_callback":
            callback_reason = str((entry.get("args") or {}).get("reason") or "Caller requested callback")

    if emergency_flagged or "flag_emergency" in tool_names:
        outcome: CallOutcome = "emergency"
        score: LeadScore = "hot"
        reason = "Emergency red-flag detected during call"
        extracted.sentiment = "negative"
    elif "book_appointment" in tool_names:
        outcome = "booked"
        score = "hot"
        reason = "Appointment booked on call"
        extracted.sentiment = "positive"
    elif "schedule_callback" in tool_names or "baad mein" in lower or "office" in lower:
        outcome = "callback"
        score = "warm"
        reason = "Caller asked for a callback"
        callback_reason = callback_reason or "Caller busy, requested callback"
    elif "wrong number" in lower or "galat number" in lower:
        outcome = "wrong_number"
        score = "cold"
        reason = "Wrong number reported"
    elif "nahi chahiye" in lower or "not interested" in lower or "mat call" in lower or "call mat karo" in lower:
        outcome = "not_interested"
        score = "cold"
        reason = "Call mat karo / DND requested" if ("mat call" in lower or "call mat karo" in lower) else "Caller declined interest"
        extracted.sentiment = "negative"
    elif not transcript:
        outcome = "no_answer"
        score = "cold"
        reason = "No conversation transcript recorded"
    else:
        outcome = "interested"
        score = "hot" if ("kal" in lower or "appointment" in lower or "fee" in lower) else "warm"
        reason = "Caller engaged in qualification"
        extracted.sentiment = "positive"

    line1 = f"Call outcome: {outcome} ({score} lead)."
    line2 = f"Patient detail: {extracted.problem or 'general inquiry'}" + (
        f", for {extracted.relation or extracted.for_whom}" if extracted.for_whom else ""
    ) + "."
    line3 = f"Next step: {callback_reason or reason}."
    return PostCallAnalysis(
        summary=f"{line1}\n{line2}\n{line3}",
        extracted=extracted,
        outcome=outcome,
        lead_score=score,
        score_reason=reason,
        callback_due_minutes=30 if outcome == "callback" else None,
        callback_reason=callback_reason,
    )


async def process_call_end(
    db: AsyncSession,
    *,
    call_id: str,
    analyzer_fn: Callable[[list[dict], list[dict], bool], PostCallAnalysis] | None = None,
) -> Call | None:
    call = (
        await db.execute(select(Call).where(Call.id == call_id).with_for_update())
    ).scalar_one_or_none()
    if call is None:
        return None
    if call.post_processed_at is not None:
        return call
    transcript = load_call_transcript(call)
    tool_logs = load_call_tool_logs(call)
    fn = analyzer_fn or analyze_transcript
    analysis = fn(transcript, tool_logs, call.emergency_flagged)

    call.summary_enc = encrypt_text(analysis.summary)
    call.extracted_enc = encrypt_text(json.dumps(analysis.extracted.model_dump()))
    call.extracted = {}
    call.outcome = analysis.outcome
    call.score_reason = analysis.score_reason
    call.post_processed_at = datetime.now(UTC)

    if call.lead_id:
        lead = (
            await db.execute(
                select(Lead).where(Lead.id == call.lead_id, Lead.clinic_id == call.clinic_id)
            )
        ).scalar_one_or_none()
        if lead is not None:
            lead.score = analysis.lead_score
            if analysis.extracted.for_whom:
                lead.for_whom = analysis.extracted.for_whom[:32]
            if analysis.extracted.relation:
                lead.relation = analysis.extracted.relation[:64]
            if analysis.extracted.patient_age is not None:
                lead.patient_age = analysis.extracted.patient_age

            stage_map = {
                "booked": "Appointment booked",
                "interested": "Interested",
                "callback": "Interested",
                "not_interested": "Lost",
                "wrong_number": "Lost",
                "no_answer": "Calling",
            }
            next_stage = stage_map.get(analysis.outcome)
            if next_stage and lead.stage != next_stage:
                lead.stage = next_stage
                if next_stage == "Lost":
                    lead.lost_reason = analysis.score_reason
            db.add(
                LeadEvent(
                    clinic_id=call.clinic_id,
                    lead_id=lead.id,
                    event_type="post_call_processed",
                    detail=f"Outcome: {analysis.outcome}, score: {analysis.lead_score}",
                )
            )

            if analysis.outcome == "callback" and call.patient_id:
                due_min = analysis.callback_due_minutes or 30
                db.add(
                    Callback(
                        clinic_id=call.clinic_id,
                        call_id=call.id,
                        lead_id=lead.id,
                        patient_id=call.patient_id,
                        due_at=datetime.now(UTC) + timedelta(minutes=due_min),
                        reason=analysis.callback_reason or "Caller requested callback",
                        status="pending",
                    )
                )

            if "dnd" in analysis.score_reason.lower() or "call mat karo" in analysis.score_reason.lower():
                patient = await db.get(Patient, lead.patient_id)
                if patient is not None:
                    await add_to_dnd(
                        db,
                        clinic_id=call.clinic_id,
                        phone=decrypt_text(patient.phone_enc),
                        reason=analysis.score_reason,
                    )
    from app.services.platform_api import enqueue_outbound_event, export_call_to_sheet

    webhook_extracted = {
        k: v
        for k, v in analysis.extracted.model_dump().items()
        if v is not None
    }
    await enqueue_outbound_event(
        db,
        clinic_id=call.clinic_id,
        event_type="call.completed",
        payload={
            "call_id": call.id,
            "patient_id": call.patient_id,
            "direction": call.direction,
            "call_type": call.call_type,
            "outcome": call.outcome,
            "summary": analysis.summary,
            "extracted": webhook_extracted,
            "recording_url": call.recording_key,
        },
    )
    await export_call_to_sheet(db, call=call, summary_text=analysis.summary)
    return call


def decrypt_summary(call: Call) -> str | None:
    if not call.summary_enc:
        return None
    return decrypt_text(call.summary_enc)


def load_call_tool_logs(call: Call) -> list[dict]:
    import json

    if call.tool_logs_enc:
        return json.loads(decrypt_text(call.tool_logs_enc))
    return list(call.tool_logs or [])


def decrypt_extracted(call: Call) -> dict:
    import json

    if call.extracted_enc:
        return json.loads(decrypt_text(call.extracted_enc))
    return dict(call.extracted or {})
