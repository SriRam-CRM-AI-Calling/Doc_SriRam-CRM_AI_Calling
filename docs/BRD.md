# Business Requirements Document (BRD)

## Purpose
Provide an Indian healthcare CRM and AI calling workspace for independent clinics, doctors and hospitals. One product supports API-only, Ads + Sheet, and Full CRM plans through feature flags.

## Business outcomes
- Respond to consenting new leads quickly and convert interested callers into appointments.
- Keep patient, lead, appointment and call history isolated per clinic.
- Reduce receptionist work through inbound reception, confirmations, reminders and follow-up automation.
- Give clinic staff clear call summaries, outcomes and next actions.

## V1 scope
Clinic setup, doctors and schedules, services/fees/FAQs, patient and lead CRM, Excel/CSV and ads/webhook leads, outbound calling, appointment booking/rescheduling/cancellation, post-call summaries, WhatsApp confirmation, inbound receptionist, and reminder/delay/post-care/review/recall flows.

## V2 scope
UPI token deposit, pharmacy handoff, home lab collection, Practo/Justdial integrations and OPD token display.

## Users
Platform owner; clinic admin; receptionist; doctor; patient or lead as an external caller.

## Success criteria
A clinic can import a consenting lead, call with the AI assistant disclosed, obtain facts from clinic tools, book an available slot, send a confirmation, and review the call summary. Staff can opt a number out. Clinics cannot see each others records.

## Constraints
India-first; Asia/Kolkata operating windows; phone data and notes require encryption; current provider rules and TRAI calling restrictions must be confirmed before live use. No diagnosis or medication advice. No HIPAA claim.
