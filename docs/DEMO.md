# Milestone A Demo Script — Excel Leads → AI Call → Slot Booked → Summary in CRM

This script demonstrates the end-to-end Milestone A healthcare flow in `Doc_CRM_AI_Calling`.

## Prerequisites
1. Stack running (`make up` or staging `https://clinicapp-qa.bsgdigitalmedia.com`), migrations applied (`make migrate`), and demo users seeded (`make seed`).
2. `platform_owner` has added at least one DID under **Owner Console → Phone numbers (DID)** and assigned it to the demo clinic.

## Demo Walkthrough (5 Steps)

1. **Clinic Onboarding (`clinic_admin`)**:
   - Sign in as `clinic_admin` → open **Settings → Clinic setup wizard**.
   - Confirm branch (`Ranchi`), doctor (`Dr. Priya`, Dental), service (`Root Canal`, fee in paise), weekly timings (`09:00–20:00`), AI agent name (`Asha`, emergency `112`), and FAQs.
   - Click **Preview prompt** on step 5 to verify Layers 1–3 merge cleanly.

2. **Import Excel / CSV Leads (`receptionist` or `clinic_admin`)**:
   - Open **Leads → Import Excel/CSV**.
   - Upload a `.csv` or `.xlsx` file with columns `name`, `phone`, `specialty`, `campaign`.
   - Map columns, check **Add to calling queue**, and run import. Verify Indian numbers normalize to `+91` and duplicate phones link to the same patient.

3. **Initiate AI Call from Lead Drawer**:
   - Open the imported lead → click **Details → Call this lead** (or **Test call** in Settings).
   - VoiceLink admission verifies clinic status, `opted_out`/`dnd` flags, and per-clinic concurrency cap before queuing the call (`recording_key`: `clinic_id/yyyy/mm/call_id.wav`).

4. **AI Tools & Guardrails During Call**:
   - During the call, the Healthcare AI uses clinic-scoped tools (`get_doctor_info`, `get_service_fee`, `find_slots`, `book_appointment`, `save_patient_details`, `send_whatsapp`) — never inventing facts or diagnosing.
   - Booking automatically moves the lead stage to **Appointment booked** and appears on the **Appointments** calendar.

5. **Post-Call Summary, Score & Dashboard**:
   - On call end, post-call intelligence generates the 3-line Hinglish summary, extracted fields (`problem`, `for_whom`, `relation`, `patient_age`, `sentiment`), outcome, and lead score (`hot`/`warm`/`cold`).
   - Open **Calls → Inspect** to review the summary, extracted JSON, speaker transcript, and tool logs, and check **Dashboard** for updated `Calls today`, `Connected %`, `Booked by AI`, and `Hot leads`.
