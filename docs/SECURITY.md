# Security Baseline and Audit Record

## Status
Requirements baseline only. No independent security audit has been run and no compliance certification is claimed. The Doctor CRM handles sensitive health-related and contact data once later modules are implemented.

## Required controls
- Clinic ID derived from authenticated membership and applied to every patient, lead, appointment, call, wallet and credential query; tests must prove cross-clinic denial.
- Passwords hashed with Argon2; access/refresh tokens use secure, httpOnly, sameSite cookies and short lifetimes. Login and public lead hooks are rate limited.
- Encrypt phone, name, medical notes, integration secrets and provider credentials at rest; never return secrets, including masked values. Keep keys outside source control.
- Parameterized SQL, strict schema validation, request size limits, file allow-list, safe generated filenames and path containment.
- VoiceLink callbacks authenticated and WebSocket streams bound to short-lived signed tokens; reject missing, expired or mismatched authentication. Confirm provider signing format before implementation.
- Enforce consent, call windows, opt-out/DND, prepaid balance and channel concurrency before dialing. Ledger every charge once per call.
- Emergency handling and clinical guardrails run at prompt and code/tool boundaries. AI does not diagnose or advise medicines.
- Private S3, least-privilege IAM, TLS, restricted CORS, redacted logs, backups and tested restore.
- Support access/correction/deletion requests and maintain audit history before any client launch.

## M0 impact
The health endpoint returns a constant status and no clinic data. M0 creates no patient routes or tables. A Vobiz-specific security.py helper is copied solely because the blueprint allow-lists it; it is not wired and does not provide the Fernet data encryption described in the blueprint. Do not use it for VoiceLink.

## Audit gate
The source repository security-audit procedure requires the exact audit scope and rough usage estimate to be stated, then explicit owner approval before running the Cloudflare security-audit skill. No skill run, production probe or live endpoint audit has occurred. Revisit before connecting a test number or live clinic.

## M11 WhatsApp security impact (15 December 2026)
Clinic WhatsApp access tokens and Meta app secrets are encrypted with the existing Fernet key and never returned by the API. Verification tokens are hashed. Each sender phone-number ID belongs to one clinic; template, patient and message reads are clinic-scoped. Webhook POST verifies the raw request bytes with HMAC-SHA256 before a status update. Outbound sends require an active sender, approved local template mapping, an eligible patient, clinic lead consent and no opt-out/DND. The outbox quarantines uncertain sends to avoid automatic duplicate delivery. Message content, recipient phone and provider error bodies are absent from lead event details. Meta approval and a live security review remain external acceptance gates.
