# Functional Requirements Document (FRD)

## Roles and core areas
- Platform owner: create/manage clinics and plans.
- Clinic admin: configure clinic, doctors, services, hours, users and integrations.
- Receptionist: manage leads, patients, appointments, walk-ins and callbacks.
- Doctor: view assigned schedule and relevant patient/visit context.

## Functional requirements
1. Clinic onboarding stores versioned clinic settings, branches, doctors, schedules, exceptions, services, fees, FAQs and call templates.
2. Patient and lead CRM deduplicates by clinic plus normalized phone; a new campaign response links to the existing patient and records consent/source.
3. Excel/CSV import previews rows, maps columns, rejects invalid inputs with reasons and limits file size/type.
4. Booking computes availability from doctor schedules, exceptions and existing appointments; a database transaction prevents double booking.
5. Call jobs enforce clinic active state, consent, DND, calling window, wallet and concurrency before dialing.
6. Voice calls disclose AI identity, ask caregiver relation, qualify with at most three short questions, and use tools for fees, doctors, addresses and slots.
7. Emergency language triggers immediate escalation using 112 plus clinic settings; medicine, diagnosis and report questions receive a safe doctor referral.
8. Post-call processing stores transcript, recording reference, short summary, extracted fields, outcome and next action.
9. WhatsApp sends only configured approved templates and logs delivery status.
10. Automation flows support appointment reminder, doctor delay, post-care check, review feedback and dormant recall with per-clinic controls.
11. Call billing uses per-second integer paise entries and an idempotent ledger; zero balance blocks new calls.
12. Public API and outbound webhooks are clinic-scoped, authenticated, signed and rate limited.

## M0 delivered behavior
GET /api/health returns service status only. The dashboard calls the endpoint and shows loading, healthy and unavailable states. Other product requirements belong to later modules.
