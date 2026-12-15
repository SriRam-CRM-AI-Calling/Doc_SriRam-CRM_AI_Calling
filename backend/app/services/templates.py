from pathlib import Path

from app.models.clinic_setup import FAQ, AgentTemplate, ClinicSettings, Doctor, Service
from app.models.identity import Clinic
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

MASTER_PROMPT_PATH = Path(__file__).resolve().parent.parent / "ai" / "prompts" / "master_v2.md"
CALL_TYPES = (
    "new_lead",
    "inbound",
    "reminder",
    "delay",
    "post_care",
    "review",
    "recall",
)


def default_clinic_settings() -> dict:
    return {
        "agent_name": "Asha",
        "agent_gender": "female",
        "languages": ["hi", "en"],
        "greeting_override": "",
        "calling_window_start": "09:00",
        "calling_window_end": "20:00",
        "emergency_number": "112",
        "transfer_number": "",
        "duty_doctor_number": "",
        "do_not_say": [],
        "offers": [],
        "review_link": "",
        "map_link": "",
        "whatsapp_enabled": True,
        "inbound_mode": "always_ai",
        "reminder_enabled": True,
        "reminder_hours_before": 3,
        "delay_enabled": True,
        "delay_whatsapp_wait_minutes": 10,
        "post_care_enabled": True,
        "review_enabled": True,
        "review_hours_after": 2,
        "recall_enabled": True,
    }


DEFAULT_TEMPLATES: dict[str, dict] = {
    "new_lead": {
        "prompt_text": (
            "GOAL: Patient ki problem samjho, sahi doctor batao, appointment book karo.\n"
            "STEPS:\n"
            '1. Greeting + AI disclosure: "Namaste {lead_name} ji, main {clinic_name} se '
            '{agent_name}, AI assistant bol rahi hoon."\n'
            '2. Purpose: "Aapne {specialty} ke liye form bhara tha, kya abhi 2 minute baat '
            'ho sakti hai?" Busy -> schedule_callback.\n'
            '3. Caregiver check: "Ye consult aapke liye hai ya family mein kisi ke liye?" '
            "Relation aur patient age save karo.\n"
            "4. Qualification (max 3 sawal): problem kya hai, kitni purani, pehle koi "
            "ilaaj/dawa li?\n"
            "5. Doctor aur fee: get_doctor_info, get_service_fee. Sirf tool ka data bolo.\n"
            "6. Slot: find_slots -> 2 option do -> book_appointment.\n"
            '7. Close: send_whatsapp(confirmation + location). "Koi aur sawal?" -> '
            "end_call.\n"
            "GUARDRAILS:\n"
            "- Diagnosis, dawa, dose ya report ka matlab kabhi mat batao. Kaho: "
            '"Ye doctor sahab hi dekh ke bata payenge."\n'
            "- Red flag (seene mein dard, saans, behoshi, tez bleeding, stroke ke "
            "lakshan): flag_emergency turant.\n"
            "- Patient ki bhasha follow karo (Hindi, Hinglish, English).\n"
            "- Ek baar mein ek sawal. Jawab 2 sentence se lamba nahi."
        ),
        "tools": [
            "get_doctor_info",
            "get_service_fee",
            "find_slots",
            "book_appointment",
            "schedule_callback",
            "send_whatsapp",
            "flag_emergency",
            "end_call",
        ],
        "outcomes": ["booked", "callback_scheduled", "not_interested", "emergency", "no_answer"],
    },
    "inbound": {
        "prompt_text": (
            "GOAL: Inbound caller ki query solve karo, doctor/fee batao, ya appointment book karo.\n"
            "STEPS:\n"
            '1. Greeting + AI disclosure: "Namaste, {clinic_name} mein aapka swagat hai, main '
            '{agent_name}, AI assistant bol rahi hoon. Kaise madad kar sakti hoon?"\n'
            "2. Intent samjho: naya appointment, reschedule, clinic timing/address, ya staff transfer.\n"
            "3. Doctor/service/FAQ tools se exact detail do; bina tool ke fact mat banao.\n"
            "4. Appointment chahiye to find_slots -> 2 option do -> book_appointment.\n"
            '5. Close: send_whatsapp(details) agar zaroori ho. "Koi aur madad?" -> end_call.'
        ),
        "tools": [
            "get_doctor_info",
            "get_service_fee",
            "find_slots",
            "book_appointment",
            "transfer_call",
            "send_whatsapp",
            "flag_emergency",
            "end_call",
        ],
        "outcomes": ["booked", "faq_answered", "transferred", "emergency"],
    },
    "reminder": {
        "prompt_text": (
            "GOAL: Upcoming appointment confirm karo ya zaroorat ho to reschedule karo.\n"
            "STEPS:\n"
            '1. Greeting + AI disclosure: "Namaste {patient_name} ji, main {clinic_name} se '
            '{agent_name}, AI assistant bol rahi hoon."\n'
            '2. Reminder: "Aapka appointment {doctor_name} ke saath {slot_time} par hai. '
            'Kya aap samay par aa payenge?"\n'
            "3. Confirm -> confirm_appointment; Reschedule -> find_slots -> reschedule_appointment.\n"
            "4. Close: send_whatsapp(location) agar zaroori ho -> end_call."
        ),
        "tools": [
            "confirm_appointment",
            "find_slots",
            "reschedule_appointment",
            "cancel_appointment",
            "send_whatsapp",
            "end_call",
        ],
        "outcomes": ["confirmed", "rescheduled", "cancelled", "no_answer"],
    },
    "delay": {
        "prompt_text": (
            "GOAL: Doctor delay ya clinic timing change ki jaankari dekar naya slot/status confirm karo.\n"
            "STEPS:\n"
            '1. Greeting + AI disclosure: "Namaste {patient_name} ji, main {clinic_name} se '
            '{agent_name}, AI assistant bol rahi hoon."\n'
            '2. Update: "{doctor_name} aaj lagbhag {delay_minutes} minute late hain. '
            'Kya aap thoda wait kar payenge ya naya slot dekhna chahenge?"\n'
            "3. Wait -> note_update; Reschedule -> find_slots -> reschedule_appointment.\n"
            "4. Close politely -> end_call."
        ),
        "tools": ["find_slots", "reschedule_appointment", "send_whatsapp", "end_call"],
        "outcomes": ["accepted_delay", "rescheduled", "cancelled", "no_answer"],
    },
    "post_care": {
        "prompt_text": (
            "GOAL: Visit ke baad comfort check karo aur kisi red flag par turant escalate karo.\n"
            "STEPS:\n"
            '1. Greeting + AI disclosure: "Namaste {patient_name} ji, main {clinic_name} se '
            '{agent_name}, AI assistant bol rahi hoon."\n'
            '2. Check-in: "Aapke haal-chaal aur visit ke baad comfort ke baare mein poochne ke '
            'liye call kiya tha. Sab theek hai?"\n'
            "3. Koi clinical sawal ya dard/red flag ho to diagnosis mat do; flag_emergency ya "
            "duty_doctor/reception transfer karo.\n"
            "4. Close -> end_call."
        ),
        "tools": ["transfer_call", "schedule_callback", "flag_emergency", "end_call"],
        "outcomes": ["doing_well", "needs_doctor_callback", "emergency", "no_answer"],
    },
    "review": {
        "prompt_text": (
            "GOAL: Clinic experience feedback lo aur khush patient ko Google review link bhejo.\n"
            "STEPS:\n"
            '1. Greeting + AI disclosure: "Namaste {patient_name} ji, main {clinic_name} se '
            '{agent_name}, AI assistant bol rahi hoon."\n'
            '2. Feedback: "Aapka pichla clinic visit kaisa raha?"\n'
            "3. Positive -> WhatsApp par review link bhejne ki permission lo -> send_whatsapp.\n"
            "4. Issue/concern -> maafi maango aur clinic_admin callback schedule karo.\n"
            "5. Close -> end_call."
        ),
        "tools": ["send_whatsapp", "schedule_callback", "end_call"],
        "outcomes": ["review_link_sent", "issue_flagged", "declined", "no_answer"],
    },
    "recall": {
        "prompt_text": (
            "GOAL: Follow-up ya routine checkup due hone par patient ko yaad dilakar slot book karo.\n"
            "STEPS:\n"
            '1. Greeting + AI disclosure: "Namaste {patient_name} ji, main {clinic_name} se '
            '{agent_name}, AI assistant bol rahi hoon."\n'
            '2. Recall: "Aapka follow-up checkup due hai. Kya hum is hafte ka ek convenient '
            'slot dekh lein?"\n'
            "3. Agree -> find_slots -> 2 option do -> book_appointment.\n"
            "4. Busy -> schedule_callback; Not interested -> opt_out/close -> end_call."
        ),
        "tools": ["find_slots", "book_appointment", "schedule_callback", "send_whatsapp", "end_call"],
        "outcomes": ["booked", "callback_scheduled", "not_interested", "no_answer"],
    },
}


async def seed_clinic_defaults(db: AsyncSession, clinic_id: str) -> None:
    existing_settings = await db.scalar(
        select(func.count()).select_from(ClinicSettings).where(ClinicSettings.clinic_id == clinic_id)
    )
    if not existing_settings:
        db.add(
            ClinicSettings(
                clinic_id=clinic_id,
                version=1,
                settings_json=default_clinic_settings(),
            )
        )
    existing_types = set(
        (
            await db.execute(
                select(AgentTemplate.call_type).where(AgentTemplate.clinic_id == clinic_id)
            )
        ).scalars()
    )
    for call_type in CALL_TYPES:
        if call_type not in existing_types:
            tpl = DEFAULT_TEMPLATES[call_type]
            db.add(
                AgentTemplate(
                    clinic_id=clinic_id,
                    call_type=call_type,
                    version=1,
                    prompt_text=tpl["prompt_text"],
                    tools=tpl["tools"],
                    outcomes=tpl["outcomes"],
                )
            )


async def build_agent_preview(db: AsyncSession, clinic: Clinic, call_type: str) -> dict:
    master_text = MASTER_PROMPT_PATH.read_text(encoding="utf-8").strip()
    template = (
        await db.execute(
            select(AgentTemplate)
            .where(AgentTemplate.clinic_id == clinic.id, AgentTemplate.call_type == call_type)
            .order_by(AgentTemplate.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    settings_row = (
        await db.execute(
            select(ClinicSettings)
            .where(ClinicSettings.clinic_id == clinic.id)
            .order_by(ClinicSettings.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    cfg = settings_row.settings_json if settings_row else default_clinic_settings()
    doctor_count = await db.scalar(
        select(func.count()).select_from(Doctor).where(Doctor.clinic_id == clinic.id, Doctor.active)
    )
    service_count = await db.scalar(
        select(func.count())
        .select_from(Service)
        .where(Service.clinic_id == clinic.id, Service.active)
    )
    faq_count = await db.scalar(select(func.count()).select_from(FAQ).where(FAQ.clinic_id == clinic.id))

    layer2 = template.prompt_text if template else DEFAULT_TEMPLATES[call_type]["prompt_text"]
    layer3_lines = [
        "# Layer 3 — Clinic Context",
        f"Clinic: {clinic.name}",
        f"Agent Name: {cfg.get('agent_name', 'Asha')} ({cfg.get('agent_gender', 'female')})",
        f"Languages: {', '.join(cfg.get('languages', ['hi', 'en']))}",
        f"Calling Window: {cfg.get('calling_window_start', '09:00')} - {cfg.get('calling_window_end', '20:00')}",
        f"Emergency Number: {cfg.get('emergency_number', '112')}",
        f"Transfer Number: {cfg.get('transfer_number') or 'Not set'}",
        f"Duty Doctor Number: {cfg.get('duty_doctor_number') or 'Not set'}",
        f"Greeting Override: {cfg.get('greeting_override') or 'Default'}",
        f"Do Not Say: {', '.join(cfg.get('do_not_say', [])) or 'None'}",
        f"Offers: {', '.join(cfg.get('offers', [])) or 'None'}",
        f"WhatsApp Enabled: {'Yes' if cfg.get('whatsapp_enabled', True) else 'No'}",
        f"Catalog Summary: {doctor_count or 0} doctors, {service_count or 0} services, {faq_count or 0} FAQs",
    ]
    merged = "\n\n".join([master_text, f"# Layer 2 — {call_type} Template\n{layer2}", "\n".join(layer3_lines)])
    return {
        "call_type": call_type,
        "template_version": template.version if template else 1,
        "settings_version": settings_row.version if settings_row else 0,
        "merged_prompt": merged,
    }

