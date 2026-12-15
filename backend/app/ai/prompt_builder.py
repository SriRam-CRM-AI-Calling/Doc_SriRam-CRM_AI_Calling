from app.core.crypto import decrypt_text
from app.models.clinic_setup import AgentTemplate, ClinicSettings
from app.models.crm import Lead, Patient
from app.models.identity import Clinic
from app.services.templates import DEFAULT_TEMPLATES, MASTER_PROMPT_PATH, default_clinic_settings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def build(
    db: AsyncSession,
    *,
    clinic_id: str,
    call_type: str = "new_lead",
    lead_id: str | None = None,
) -> str:
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None:
        raise ValueError("Clinic not found")

    master_text = MASTER_PROMPT_PATH.read_text(encoding="utf-8").strip()
    tpl = (
        await db.execute(
            select(AgentTemplate)
            .where(AgentTemplate.clinic_id == clinic_id, AgentTemplate.call_type == call_type)
            .order_by(AgentTemplate.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    layer2 = tpl.prompt_text if tpl else DEFAULT_TEMPLATES.get(call_type, DEFAULT_TEMPLATES["new_lead"])["prompt_text"]

    cfg_row = (
        await db.execute(
            select(ClinicSettings)
            .where(ClinicSettings.clinic_id == clinic_id)
            .order_by(ClinicSettings.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    cfg = cfg_row.settings_json if cfg_row else default_clinic_settings()

    layer3 = "\n".join(
        [
            "# Layer 3 — Clinic Settings",
            f"clinic_name: {clinic.name}",
            f"agent_name: {cfg.get('agent_name', 'Asha')}",
            f"languages: {', '.join(cfg.get('languages', ['hi', 'en']))}",
            f"emergency_number: {cfg.get('emergency_number', '112')}",
            f"offers: {', '.join(cfg.get('offers', [])) or 'None'}",
            f"do_not_say: {', '.join(cfg.get('do_not_say', [])) or 'None'}",
            f"greeting_override: {cfg.get('greeting_override') or 'Default'}",
        ]
    )

    sections = [master_text, f"# Layer 2 — {call_type}\n{layer2}", layer3]

    if lead_id is not None:
        row = (
            await db.execute(
                select(Lead, Patient)
                .join(Patient, Lead.patient_id == Patient.id)
                .where(Lead.id == lead_id, Lead.clinic_id == clinic_id, Patient.clinic_id == clinic_id)
            )
        ).one_or_none()
        if row is not None:
            lead, patient = row
            sections.append(
                "\n".join(
                    [
                        "# Lead Context",
                        f"lead_name: {decrypt_text(patient.name_enc)}",
                        f"specialty: {lead.specialty or 'General'}",
                        f"campaign: {lead.campaign or 'direct'}",
                        f"for_whom: {lead.for_whom or 'unknown'}",
                        f"relation: {lead.relation or 'unknown'}",
                        f"patient_age: {lead.patient_age if lead.patient_age is not None else 'unknown'}",
                    ]
                )
            )
    return "\n\n".join(sections)
