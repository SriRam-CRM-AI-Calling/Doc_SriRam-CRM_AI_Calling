# Doctor CRM AI Calling — Blueprint and Module Prompts\n\nSource transcription of the user-provided 31-page PDF. The PDF is retained in docs/source for visual reference.\n\n## Source page 1\n\nDoctor CRM AI Calling — Blueprint &
Module Prompts
Dec 14, 2026 · arvind gupta
Decisions and scope
Doctor CRM ek naya, alag product hai. Purane BSG AI Calling code se sirf voice/telephony
wali files copy hongi. Purane repo mein ek bhi change nahi hoga.
Cheez Decision
Domain (abhi) Sirf Healthcare: doctor, clinic, hospital. Koi aur
domain abhi nahi
GitHub Naya account, repo Doc_CRM_AI_Calling (fresh
repo, purane ka fork ya branch nahi)
Hosting Naya AWS account, region Mumbai (ap-south-1)
URL clinicapp.bsgdigitalmedia.com (spelling check:
bsgdigitalmedia , beech mein extra "i" nahi)
DB, backend, storage Sab naya: naya Postgres, naya S3 bucket, naye API
keys
Telephony Wahi VoiceLink account aur wahi testing number. Is
project ke liye alag client_id / alag bot
Voice engine (v1) Gemini Live (Vertex) wala pipeline, jo loan calls pe
already chal raha hai. Ek hi engine se start
Coding Module by module, har module ek alag AI session.
Har session AGENTS.md + docs/PROGRESS.md padh
ke shuru hoga
Purane plan se badlav: pehle wale generic "AI Calling CRM" plan mein Supabase + Vercel
tha. Is Doctor build ke liye aapne AWS pe sab kuch rakhne ka decision liya hai, isliye ye doc
usko replace karta hai.
1 / 31\n\n## Source page 2\n\nEk product, teen tier. Blueprint ke Tier 1 (API), Tier 2 (Ads + Sheet) aur Tier 3 (Full CRM)
teen alag code nahi honge. Ek hi core banega, aur tier sirf feature toggles honge. Pehle
Tier 3 ka core banega, kyunki Tier 2 aur Tier 1 usi ke subset hain.
Version 1 mein: clinic setup, doctors aur slots, patient/lead CRM, Excel aur ad leads, AI
outbound call, appointment booking, post-call summary, WhatsApp confirmation, inbound
receptionist, aur 5 automation flows (reminder, delay, post-treatment, review, recall).
Version 2 mein (baad mein): UPI token deposit, pharmacy handoff, lab home collection,
Practo/Justdial integration, OPD token display system.
Blueprint review: kya rakhna, kya badalna
Aapka blueprint sahi direction mein hai. 7 flows aur 5 edge cases doctor client ki asli
problems pakadte hain. Neeche wale points theek karne se ye build karne layak ban jaata
hai.
Blueprint ka point Problem Kya karein
"Redis / BullMQ" queue BullMQ Node.js ka hai, aapka v1 mein Postgres jobs table +
voice code Python (FastAPI) Python worker. Redis tab, jab
mein hai clinics 20+ ho jaayein
"TRAI 9 AM - 8 PM Exact window aur DND rules Calling window har clinic ki
strict" ka source abhi doc mein nahi setting ho (default 9 AM - 8 PM).
Current TRAI rules VoiceLink se
confirm karein. Har lead ka
consent (form bhara, khud call
kiya) DB mein save ho
"DISHA / HIPAA DISHA ek draft bill tha; India ke DPDP Act ke hisaab se:
compliance" HIPAA US ka law hai consent, data isolation, delete
request, encryption. Marketing
mein "HIPAA compliant" mat
likhein
"Clinical LLM Brain", AI diagnosis ya dawa ki salah AI sirf info leta hai aur escalate
symptom score na de karta hai. Dawa, dose ya diagnosis
ke sawal pe: "Doctor sahab hi bata
payenge" + callback
2 / 31\n\n## Source page 3\n\nBlueprint ka point Problem Kya karein
Emergency: "108 ko call 108 har state mein Emergency number clinic setting
karein" ambulance number nahi hota mein ho (default 112 + clinic ka
emergency number)
Margin: ₹1.80 cost, Asli cost abhi measure nahi Placeholder maanein. Pehle 50
₹4.50 price hui test calls ka STT/LLM/TTS +
VoiceLink cost nikaal ke price fix
karein
Flow 3: ₹200 UPI token Payment gateway v2. v1 mein sirf reminder +
(Razorpay) chahiye confirm/reschedule
Practo / Justdial / 1mg Inki open API generally nahi v2. v1 mein Meta, Google Ads lead
milti form, website webhook, Excel
"Setup: 5 / 10 / 15 mins" Ye sales promise hai, abhi Target rakhein. Asli onboarding:
measured nahi form + data sheet + 20 test calls =
1-2 din
Concurrency 2-25 calls Abhi VoiceLink pe 1 channel Code mein concurrency per clinic
hai ho, lekin testing 1 channel pe.
Demo se pehle channels
badhayein
AI "bol rahi hoon" Sahi hai, rakhein Opening line mein hamesha
disclosure batayein ki ye AI assistant hai
Jo bilkul sahi hai aur waise hi banega: speed-to-lead, caregiver detection ("consult aapke
liye hai ya family ke liye?"), busy hone pe smart callback, walk-in attribution, delay
broadcast, review booster (4-5 star public link, 1-3 private complaint), dormant recall, per-
clinic data isolation, central API keys aur prepaid wallet.
Old code: reuse vs build new
Purane code ka sirf ~25% (voice aur telephony) kaam aayega. CRM, data model, frontend
aur automation lagbhag 75% naya banega. Ye 14 Dec 2026 ko local folder AI_Calling
Agent_Shreyas Raj (branch fix/add-minutes-during-hold , commit 982aed4 ) padh ke
likha gaya hai.
3 / 31\n\n## Source page 4\n\nPurana system kya hai: FastAPI (Python) backend, SQLite database ( calling_agent.db ),
vanilla JS frontend, app.py 3,569 lines aur voice_pipeline.py 3,107 lines. Business logic
business_type == 'loan_recovery' jaise if-branches mein bikhra hai.
Copy karke reuse (thoda cleanup ke saath)
Purani file ( backend/ ) Naye repo mein kaam Kitna change
voicelink_client.py VoiceLink outbound Kam: env names aur naya
add_lead , number sync client_id
media_bridge.py , g711.py , VoiceLink WebSocket Kam
speech_audio.py audio (A-law/mu-
law/L16)
gemini_live_pipeline.py , Gemini Live speech-to- Medium: loan branches
gemini_transport.py speech call hatao, tools generic
banao
call_admission.py Concurrency slot, Medium: SQLite se
inbound admit Postgres
call_recording.py , Two-sided recording, Medium: local disk se S3
call_artifacts.py transcript
greeting_cache.py Opening line ka pehle se Kam
bana audio
security.py (Fernet encryption) Patient data encryption Kam
call_outcomes.py , Call outcome, per-call Medium
usage_metrics.py cost
tests/test_voicelink.py VoiceLink tests ka base Kam
Copy NAHI karna
loan_* (4 files), real_estate_prompt.py , rumik_* aur gemini_rumik_pipeline.py ,
groq_* , gladia_* , deepgram_* , sarvam_all_adapter.py , vobiz_client.py ,
experimental_clients.py , migrate_to_modular.py , app.py aur admin_api.py (god
files: inse sirf idea lein, code nahi), database.py (SQLite), purana frontend aur BSG-CRM
folder.
4 / 31\n\n## Source page 5\n\nDeepgram/Sarvam pipelines baad mein "voice stack registry" module mein laa sakte hain.
v1 ek engine pe rahega.
Bilkul naya banega
Multi-clinic tenancy aur login, clinic/doctor/slot setup, patient-lead CRM aur pipeline,
Excel import with column mapping, appointment calendar, healthcare prompt layers aur
tools, lead ingestion webhooks, queue aur compliance, post-call summary, WhatsApp,
automation flows, wallet billing, public API, aur poora React frontend.
5-layer design for the Doctor domain
Har call ka prompt 5 layers jod ke banega. Koi clinic ka data hardcode nahi hoga. Naya
clinic = form bharo + sheet upload karo, code nahi.
Layer Doctor domain mein kya Kaun banata hai Kahan rehta hai
1. Master Hinglish, polite, chhote Aap, ek baar prompts/master.md (code
prompt jawab, interrupt handle, mein, versioned)
AI disclosure, galat info
kabhi nahi, data hamesha
tool se
2. Healthcare Call type ke hisaab se Aap, har call agent_templates table
template goal aur script: new lead, type ka ek (version ke saath)
inbound, reminder, delay,
post-treatment, review,
recall. Medical guardrails
3. Clinic Clinic naam, agent naam Onboarding clinic_settings (har
settings (jaise "Priya"), doctors, form se clinic ka versioned copy)
timings, fees, offers, kya
NAHI bolna, transfer
number, emergency
number, calling window
4. Clinic data Doctors, specialties, Sheet upload ya doctors , services ,
treatments + fees, CRM screen schedules , faqs tables
weekly slots,
branches/address, FAQ
5 / 31\n\n## Source page 6\n\nLayer Doctor domain mein kya Kaun banata hai Kahan rehta hai
5. Tools AI call ke beech data laata Aap, ek baar, backend/app/tools/
hai aur kaam karta hai sab clinics ke
liye
+ Lead info Patient naam, city, kaunse CRM / ad leads , patients
ad/specialty se aaya, webhook
purani visit
6 / 31\n\n## Source page 7\n\nLayer 5: healthcare tools (v1)
Tool Kya karta hai
get_clinic_info(topic) Address, timing, parking, map link,
branch
get_doctor_info(specialty or name) Kaun doctor, qualification, kis din baithte
hain
get_service_fee(service) Consultation ya treatment ki fee (range
ho to range bole)
find_slots(doctor, date_pref) Agle 2-3 khaali slot
book_appointment(slot_id, patient, Slot lock + appointment banao
for_whom)
reschedule_or_cancel(appointment_id, Reminder call ke liye
new_slot)
save_patient_details(fields) Problem, kitni purani, caregiver relation,
age, budget, timeline
schedule_callback(when, reason) "Office mein hoon" wale case
send_whatsapp(type) Location, appointment confirmation,
doctor profile
transfer_to_human(reason) Reception ko transfer
flag_emergency(symptom) Red flag: emergency number bolo, alert
bhejo, transfer
end_call(outcome) Outcome save karke call band
Sabse zaroori rule: fee, slot, address aur doctor ka naam hamesha tool se aaye. Tool se
data na mile to AI kahe: "Main exact detail WhatsApp pe bhej deti hoon" ya reception se
jod de.
7 / 31\n\n## Source page 8\n\nHealthcare template ka core text (Layer 2, new-lead call)
GOAL: Patient ki problem samjho, sahi doctor batao, appointment book karo.
STEPS:
1. Greeting + AI disclosure: "Namaste {lead_name} ji, main {clinic_name} se
{agent_name}, AI assistant bol rahi hoon."
2. Purpose: "Aapne {specialty} ke liye form bhara tha, kya abhi 2 minute baat
ho sakti hai?" Busy -> schedule_callback.
3. Caregiver check: "Ye consult aapke liye hai ya family mein kisi ke liye?"
Relation aur patient age save karo.
4. Qualification (max 3 sawal): problem kya hai, kitni purani, pehle koi
ilaaj/dawa li?
5. Doctor aur fee: get_doctor_info, get_service_fee. Sirf tool ka data bolo.
6. Slot: find_slots -> 2 option do -> book_appointment.
7. Close: send_whatsapp(confirmation + location). "Koi aur sawal?" ->
end_call.
GUARDRAILS:
- Diagnosis, dawa, dose ya report ka matlab kabhi mat batao. Kaho: "Ye doctor
sahab hi dekh ke bata payenge."
- Red flag (seene mein dard, saans, behoshi, tez bleeding, stroke ke
lakshan): flag_emergency turant.
- Patient ki bhasha follow karo (Hindi, Hinglish, English).
- Ek baar mein ek sawal. Jawab 2 sentence se lamba nahi.
Architecture, infra, repo layout
v1 poora ek EC2 server pe chalega (Docker Compose). Ye sasta hai aur ek aadmi manage
kar sakta hai. Clinics badhne pe Postgres ko RDS aur worker ko alag server pe le jaayenge,
code change ke bina.
8 / 31\n\n## Source page 9\n\nv1 architecture · 1 EC2 server, 3 external services
Patient ka call ya ad lead pehle Caddy/VoiceLink se aata hai. Voice service Gemini se baat
karti hai aur tools ke through backend ka data use karti hai.
Tech stack
Part Choice Kyun
Backend Python 3.12, FastAPI, SQLAlchemy 2, Purana voice code Python mein
Alembic hai, seedha copy ho jaayega
Database Postgres 16 Multi-clinic ke liye SQLite theek
nahi
Queue / Postgres jobs table ( FOR UPDATE Redis ki zaroorat nahi v1 mein
scheduler SKIP LOCKED ) + ek worker process
Frontend React + Vite + TypeScript + Tailwind + CRM screens (kanban, calendar,
shadcn/ui tables) ke liye vanilla JS mushkil
Files S3 (recordings, Excel, exports) Server disk full na ho
9 / 31\n\n## Source page 10\n\nPart Choice Kyun
Server EC2 t3.medium, ap-south-1, Elastic IP, Mumbai = kam latency
Ubuntu 24.04
HTTPS Caddy (auto SSL) Purane project mein bhi yahi
Domain bsgdigitalmedia.com ke DNS mein A Staging ke liye clinicapp-qa
record: clinicapp -> Elastic IP
URLs
https://clinicapp.bsgdigitalmedia.com = CRM app
https://clinicapp.bsgdigitalmedia.com/api/... = backend
wss://clinicapp.bsgdigitalmedia.com/api/voicelink/stream = VoiceLink media
https://clinicapp.bsgdigitalmedia.com/api/voicelink/webhook = call events
https://clinicapp.bsgdigitalmedia.com/api/hooks/{clinic_key}/lead =
website/ad leads
Repo layout ( Doc_CRM_AI_Calling )
Doc_CRM_AI_Calling/
AGENTS.md # sab AI tools ke liye rules (CLAUDE.md aur GEMINI.md
isi ko point karein)
docs/
BLUEPRINT.md # ye doc (export karke)
PROGRESS.md # kaunsa module done, kya pending, known issues
DECISIONS.md # har bada decision, date ke saath
backend/
app/
api/ # routes: auth, clinics, leads, appointments, calls,
hooks
core/ # config, db, security, tenancy
models/ # SQLAlchemy models
services/ # business logic (crm, booking, billing)
voice/ # purane code se copy: voicelink, media_bridge,
gemini_live
ai/ # prompts/, tools/, guardrails, prompt_builder
workers/ # queue, schedulers, post_call
integrations/ # meta, google_ads, whatsapp, sheets
migrations/
10 / 31\n\n## Source page 11\n\ntests/
frontend/ # React app
infra/ # docker-compose.yml, Caddyfile, .env.example,
deploy.sh
Data model
Har table mein clinic_id hoga (sirf platform-level tables ko chhod ke). Har query clinic
ke scope mein chalegi, isse ek clinic ka patient data doosre ko kabhi nahi dikhega. Phone
number, naam aur medical notes Fernet se encrypted rahenge.
Group Tables Zaroori columns
Platform clinics , users , memberships , role: platform_owner ,
phone_numbers , api_keys , clinic_admin , receptionist ,
audit_log doctor ; phone number: did,
channels, inbound/outbound,
clinic_id
Clinic setup clinic_settings (versioned settings: agent_name,
(Layer 3, 4) JSON), doctors , services , calling_window,
doctor_schedules , emergency_number,
schedule_exceptions , faqs , transfer_number, do_not_say[],
branches offers[]
Templates agent_templates call_type (new_lead, inbound,
(Layer 2) reminder, delay, post_care,
review, recall), version,
prompt_text, tools[], outcomes[]
CRM patients , leads , lead_events , lead: source, campaign, ad_id,
tags , notes specialty, stage, score
(hot/warm/cold),
consent_source, consent_at,
for_whom, relation, patient_age
Booking appointments doctor_id, slot_start, status
(booked, confirmed, rescheduled,
cancelled, no_show, visited),
source (ai_call, staff, walk_in)
11 / 31\n\n## Source page 12\n\nGroup Tables Zaroori columns
Calling call_jobs , calls , callbacks , call_job: type, run_after,
dnd_numbers attempts, status; call: direction,
duration_sec, recording_key,
transcript, summary, extracted
(JSON), outcome, cost_paise
Messaging whatsapp_messages , template_name, status, error
message_templates
Automation campaigns , campaign_runs flow type, filter (JSON), schedule
Billing wallets , wallet_ledger , balance in paise, per-second rate,
price_plans low-balance alert
Integrations integrations , Meta page token (encrypted),
webhook_endpoints , Sheet ID, outbound webhook URL
import_jobs , column_mappings
Lead stages (pipeline): New -> Calling -> Contacted -> Interested -> Appointment
booked -> Visited -> Treatment started -> Lost. Har stage change lead_events mein log
hoga.
Deduplication: same clinic mein same phone number = same patient. Naya ad form aane
pe naya lead banega, lekin purane patient se link hoga.
Call flows mapped to tools
Aapke blueprint ke 7 flows sab ek hi engine pe chalenge. Har flow = ek trigger + ek Layer 2
template + kuch tools. Naya flow = naya template, naya code nahi.
# Flow Trigger Template Tools Module
1 Ad lead speed- Meta/Google/website lead new_lead find_slots, M7,
to-lead aaya, 30 sec mein call book_appointment, M10
save_patient_details,
send_whatsapp,
schedule_callback
2 Inbound Patient ne clinic number pe inbound get_clinic_info, M12
receptionist call kiya get_service_fee, find_slots,
(24x7) book_appointment,
transfer_to_human
12 / 31\n\n## Source page 13\n\n# Flow Trigger Template Tools Module
3 No-show Appointment se 3 ghante reminder reschedule_or_cancel, M13
reminder pehle send_whatsapp (UPI v2
mein)
4 OPD delay Reception ne "Delay 1.5 hr" delay send_whatsapp, M13
broadcast button dabaya reschedule_or_cancel
5 Post-treatment Procedure ke 48 ghante post_care save_patient_details (pain 1- M13
check baad 10, fever, bleeding),
flag_emergency
6 Review Visit ke 2 ghante baad review send_whatsapp (4-5: M13
booster Google review link),
escalate (1-3: manager ko
private)
7 Dormant recall Filter: 6 mahine se visit recall find_slots, M13
nahi book_appointment
13 / 31\n\n## Source page 14\n\nEdge cases har flow mein
Case Behaviour
Medical emergency Script turant rukti hai: emergency number bolo,
flag_emergency , duty doctor ko SMS/WhatsApp
alert, reception ko transfer
Caregiver Pehla sawal: "aapke liye ya family ke liye?" Patient
naam, relation, age alag save
Bhasha Patient jis bhasha mein bole usi mein jawab (Gemini
Live khud handle karta hai, prompt mein rule)
Busy / meeting schedule_callback with time. Time na bataye to
default: shaam 6:30 PM, calling window ke andar
Walk-in Reception phone number daale -> purana lead mila
to stage "Visited" aur ad campaign ko credit
Number galat / not interested Outcome save, lead "Lost" with reason, dobara call
nahi
"Call mat karo" Number dnd_numbers mein, sab future calls band
Dawa / report ka sawal "Doctor sahab hi bata payenge" + callback ya
transfer
Ek call ke baad (har flow)
1. VoiceLink webhook se call end.
2. Recording S3 mein, transcript save.
3. LLM se summary + extracted fields (problem, duration, for_whom, budget, timeline,
sentiment) JSON mein.
4. Lead score (hot/warm/cold) aur stage update.
5. Wallet se per-second charge.
6. Tier 1 clinic ho to unke CRM pe webhook; Tier 2 ho to Google Sheet row + WhatsApp
group alert.
14 / 31\n\n## Source page 15\n\nModule plan and order
17 modules hain. M0 se M8 ke baad pehla doctor demo ho sakta hai. Har module ek AI
session mein, aur bada ho to part A / part B mein todein. Ek module poora (tests pass,
PROGRESS.md update, git commit) hone ke baad hi agla shuru karein.
# Module Done hone pe kya milega Pehle Size
chahiye
M0 Repo bootstrap Folder structure, AGENTS.md, - S
docker-compose (Postgres),
FastAPI hello, React hello,
purani voice files copy
M1 Tenancy, auth, owner Login, clinics, users, roles, M0 M
console clinic_id scoping, owner "clinics
list"
M2 Clinic setup (Layer 3, Onboarding form, doctors, M1 M
4) + templates (Layer services/fees, weekly schedule,
2) FAQ, 7 templates seed
M3 Patient & lead CRM Leads list + kanban, patient M1 L
profile, notes, tags, dedupe, (A/B)
Excel import with column
mapping
M4 Appointments & Slot engine, M2, M3 M
calendar book/reschedule/cancel,
calendar view, walk-in entry
M5 AWS staging deploy EC2 + Caddy + clinicapp-qa M1 M
subdomain live, GitHub Actions
deploy, S3 bucket
M6 Voice core port VoiceLink outbound + inbound M5 L
stream + webhook, Gemini (A/B)
Live, "Test call" button,
recording
M7 Healthcare AI brain Prompt builder (5 layers), 12 M4, M6 L
tools, guardrails, new_lead (A/B)
template live
15 / 31\n\n## Source page 16\n\n# Module Done hone pe kya milega Pehle Size
chahiye
M8 Post-call intelligence Summary, extracted fields, lead M7 M
score, stage update, call detail
page with audio
Milestone Doctor demo Excel leads -> AI call -> slot M0-M8
A book -> summary in CRM
M9 Queue & compliance Calling window, DND, retries M8 M
with time-shift, callbacks, per-
clinic concurrency, campaign
start/pause
M10 Lead ingestion Website webhook, Meta Lead M9 M
Ads, Google Ads lead form,
speed-to-lead trigger, source
tracking
M11 WhatsApp Cloud API adapter, templates, M8 M
confirmation + location after
call, message log
M12 Inbound receptionist Clinic number pe incoming call M7, M11 M
-> AI, after-hours mode,
transfer
M13 Automation flows Reminder, delay broadcast, M9, M11 L
post-care, review, recall (flows (A/B)
3-7)
M14 Wallet & billing Per-second billing, ledger, M8 M
manual recharge by owner, low-
balance stop, usage report
M15 Tier 1 / Tier 2 + toggles Public API + API keys, outbound M10 M
webhooks, Google Sheet
export, feature toggles per
clinic
M16 Production go-live clinicapp prod env, backups, all M
monitoring, error alerts,
security review
16 / 31\n\n## Source page 17\n\nSize: S = 1 session, M = 1-2 sessions, L = 2-3 sessions (A/B parts).
Order kyun aisa: deploy (M5) voice (M6) se pehle hai, kyunki VoiceLink ke webhook aur
WebSocket ko public HTTPS URL chahiye. Localhost pe asli call test nahi hogi.
Master context prompt (AGENTS.md)
Ye file M0 mein repo ke root pe banegi. Claude, Codex aur Gemini teeno isko padhenge
( CLAUDE.md aur GEMINI.md mein sirf ek line: "Read AGENTS.md"). Isse quota khatam
hone pe AI badalne se kaam nahi bigdega.
# AGENTS.md: Doc_CRM_AI_Calling
## What this is
Multi-clinic Healthcare CRM with an AI voice agent for Indian doctors,
clinics and hospitals.
One product, feature toggles for 3 tiers: Tier 1 API only, Tier 2 Ads +
Sheet, Tier 3 full CRM.
Live URL: https://clinicapp.bsgdigitalmedia.com (staging: clinicapp-
qa.bsgdigitalmedia.com)
Only the Healthcare domain exists. Do not add other industries.
## Read before every task
1. This file. 2. docs/BLUEPRINT.md (full design). 3. docs/PROGRESS.md (what
is done).
4. The files of the module you are asked to build. Read existing code before
writing new code.
## Stack (do not change without asking)
Backend: Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic v2,
Postgres 16.
Queue: Postgres jobs table with FOR UPDATE SKIP LOCKED + one worker process.
No Redis, no Celery.
Frontend: React + Vite + TypeScript + Tailwind + shadcn/ui + TanStack Query.
Voice: VoiceLink telephony (WebSocket media + webhooks) + Gemini Live
(Vertex) speech-to-speech.
Files: AWS S3. Deploy: Docker Compose on one EC2 (ap-south-1) behind Caddy.
## Hard rules
- Every clinic-owned table has clinic_id. Every query is scoped by the
current user's clinic_id via the
tenancy helper in app/core/tenancy.py. Never write an unscoped query on
17 / 31\n\n## Source page 18\n\nclinic data.
- Patient phone, name and medical notes are encrypted at rest
(app/core/security.py, Fernet).
- No business_type if-branches. Behaviour differences come from
agent_templates and clinic_settings.
- AI facts (fees, slots, doctors, address) come ONLY from tools. Never put
clinic data in code or prompts.
- AI never diagnoses, never suggests medicine or dose. Emergency red flags ->
flag_emergency tool.
- Secrets only in .env (never commit). Add every new env var to
infra/.env.example.
- Money is integer paise. Times are stored in UTC, shown in Asia/Kolkata.
- Keep files under ~400 lines. Split instead of growing a god file.
- The old repo "AI_Calling Agent_Shreyas Raj" is READ-ONLY reference. Never
edit it, never push to it.
## How to work
- Build ONLY the module asked for. If you find something needed from another
module, write it in
docs/PROGRESS.md under "Needs later" and stop; do not build it.
- Write tests (pytest for backend, vitest for frontend) for every service and
API route you add.
- Run tests and the linter (ruff, eslint) before saying a module is done.
Show the output.
- Add Alembic migrations for every schema change. Never edit an old
migration.
- At the end: update docs/PROGRESS.md (done, files changed, how to test,
known issues), then
make one git commit: "M<n>: <module name>". Do not push unless asked.
- If something is unclear, ask before coding. Do not guess business rules.
## Commands
make up (docker compose up), make test, make lint, make migrate, make seed
Module-wise coding prompts
Har session mein pehle ye common header paste karein, phir us module ka prompt. Ek
session = ek module (ya uska part A/B).
18 / 31\n\n## Source page 19\n\nCommon header (har prompt ke upar)
You are working in the repo Doc_CRM_AI_Calling.
First read AGENTS.md, docs/BLUEPRINT.md and docs/PROGRESS.md, then the
existing code this module touches.
Build ONLY the module below. Do not start the next module.
Before coding, reply with a short plan (files to create/change, tables,
endpoints, tests) and wait for my OK.
When done: run tests + lint and show output, update docs/PROGRESS.md, make
one git commit "M<n>: <name>".
M0: Repo bootstrap
Module M0: Repo bootstrap.
Create the repo structure from docs/BLUEPRINT.md
(backend/app/{api,core,models,services,voice,ai,workers,integrations},
frontend, infra, docs).
- backend: FastAPI app with /api/health, settings via pydantic-settings,
async SQLAlchemy + Alembic wired to Postgres, pytest setup, ruff.
- frontend: React + Vite + TS + Tailwind + shadcn/ui, one page that calls
/api/health.
- infra/docker-compose.yml: postgres:16, api, worker (placeholder), frontend
dev. Makefile: up, test, lint, migrate, seed.
- infra/.env.example with all vars (DATABASE_URL, SECRET_KEY, FERNET_KEY,
VOICELINK_*, GOOGLE_*, AWS_*, PUBLIC_BASE_URL).
- Copy these files from the old repo (read-only path:
<OLD_REPO_PATH>/backend) into backend/app/voice/ WITHOUT changing logic yet:
voicelink_client.py, media_bridge.py, g711.py, speech_audio.py,
gemini_live_pipeline.py, gemini_transport.py,
call_admission.py, call_recording.py, call_artifacts.py, greeting_cache.py,
security.py, call_outcomes.py, usage_metrics.py.
Also copy tests/test_voicelink.py into backend/tests/legacy/ (skipped for
now).
Add backend/app/voice/README.md listing each file, where it came from, and
its old imports that will break.
- Create AGENTS.md (text in BLUEPRINT), CLAUDE.md and GEMINI.md (one line:
Read AGENTS.md), docs/PROGRESS.md, docs/DECISIONS.md.
Do NOT wire the voice files into the app yet (that is M6). Done = docker
compose up works, /api/health ok, tests pass.
19 / 31\n\n## Source page 20\n\nM1: Tenancy, auth, owner console
Module M1: Multi-clinic tenancy and auth.
- Tables: clinics, users, memberships(user_id, clinic_id, role), audit_log.
Roles: platform_owner, clinic_admin, receptionist, doctor.
- Email + password login (argon2), JWT access + refresh in httpOnly cookie.
Password reset can be a TODO.
- app/core/tenancy.py: dependency that gives current_user +
current_clinic_id; a helper/base query that ALWAYS filters by clinic_id.
Write a test that proves a receptionist of clinic A gets 404 on clinic B's
record.
- Platform owner screens: list/create clinics, create clinic admin user,
enable/disable clinic.
- Clinic screens: login, top bar with clinic name, left nav (Dashboard,
Leads, Patients, Appointments, Calls, Settings), user management for
clinic_admin.
- audit_log row for login, user create, role change.
- Seed: one platform owner, one demo clinic "Demo Dental Clinic, Ranchi" with
an admin and a receptionist.
20 / 31\n\n## Source page 21\n\nM2: Clinic setup and templates
Module M2: Clinic setup (Layer 3 + 4) and agent templates (Layer 2).
- Tables: clinic_settings (versioned JSON; every save = new version),
branches, doctors, services (name, specialty, fee_min, fee_max paise),
doctor_schedules (weekday, start, end, slot_minutes, branch),
schedule_exceptions (date, off/leave), faqs, agent_templates.
- clinic_settings fields: agent_name, agent_gender, languages,
greeting_override, calling_window_start/end, emergency_number (default 112),
transfer_number, duty_doctor_number, do_not_say[], offers[], review_link,
map_link, whatsapp_enabled.
- Settings UI as an onboarding wizard: 1 Clinic info, 2 Doctors, 3 Services &
fees, 4 Timings, 5 AI agent, 6 FAQ.
- Excel/CSV upload for doctors, services and FAQ (simple fixed columns here;
full column mapping comes in M3).
- agent_templates: seed 7 templates (new_lead, inbound, reminder, delay,
post_care, review, recall) using the
"Healthcare template" text in BLUEPRINT as the new_lead body; write the
other 6 in the same style.
Each clinic gets its own copy on creation (copy-on-create), editable by
platform_owner only.
- Endpoint GET /api/clinic/agent-preview?call_type=new_lead returns the
merged text of layers 1-3 (no tools yet) for review.
21 / 31\n\n## Source page 22\n\nM3: Patient and lead CRM (part A: core, part B: import)
Module M3-A: Patients and leads.
- Tables: patients, leads, lead_events, tags, notes (see BLUEPRINT data
model). Phone stored encrypted + a hashed column for lookup.
- Dedupe: same clinic + same phone = same patient; a new lead links to the
existing patient.
- Lead stages: New, Calling, Contacted, Interested, Appointment booked,
Visited, Treatment started, Lost (with reason).
- UI: leads table (filters: stage, source, specialty, date, score), kanban by
stage (drag to change stage), lead drawer
(details, timeline from lead_events, notes, tags), patient profile (all
leads, appointments, calls).
- Manual "Add lead" form with consent_source (form, called_us, walk_in,
staff_entered).
Module M3-B: Excel import with column mapping.
- Upload xlsx/csv -> show first 10 rows -> user maps columns to fields (name,
phone, city, specialty, campaign, notes, custom fields).
- Save mapping per clinic (column_mappings) so the next upload auto-maps.
Show rejected rows (bad phone, duplicate) with reasons.
- Normalise Indian phone numbers to E.164 (+91). Import runs as an import_job
with progress.
- Option on import: "Add to calling queue" (just sets a flag; queue is M9).
M4: Appointments and calendar
Module M4: Appointments.
- Table: appointments (see BLUEPRINT). Slot engine service: given doctor +
date range, return free slots from
doctor_schedules minus exceptions minus booked appointments. Prevent double
booking with a DB unique constraint + row lock.
- Service functions (these will become AI tools in M7, keep them pure and
tested): find_slots, book_appointment,
reschedule_appointment, cancel_appointment, mark_visited, mark_no_show.
- UI: day/week calendar per doctor, click slot to book, drag to reschedule,
appointment drawer.
- Walk-in: receptionist enters phone -> if an existing lead matches, stage =
Visited and the lead's campaign gets credit.
- Lead stage auto-update: booked -> "Appointment booked", visited ->
"Visited".
22 / 31\n\n## Source page 23\n\nM5: AWS staging deploy
Module M5: Deploy staging to AWS.
Give me step-by-step instructions for the parts I must click myself (AWS
console, DNS), and write the code/scripts for the rest.
- EC2 t3.medium Ubuntu 24.04 in ap-south-1, Elastic IP, security group 22 (my
IP only), 80, 443.
- DNS: A record clinicapp-qa.bsgdigitalmedia.com -> Elastic IP (I will add it
at my DNS provider).
- infra/docker-compose.prod.yml: caddy, api, worker, postgres (volume),
frontend built and served by caddy.
- Caddyfile: HTTPS, /api/* -> api (WebSocket upgrade allowed), everything
else -> frontend; redact secrets in logs.
- S3 bucket (private) + IAM user/role with access only to that bucket.
- GitHub Actions: on push to main -> run tests -> ssh deploy (docker compose
pull/build + alembic upgrade).
- Nightly pg_dump to S3, keep 14 days.
Done = https://clinicapp-qa.bsgdigitalmedia.com login works with the seed
users.
23 / 31\n\n## Source page 24\n\nM6: Voice core port (part A: outbound, part B: inbound + recording)
Module M6-A: Port the voice core (outbound).
The files in backend/app/voice/ were copied from the old repo in M0. Make
them work in this app:
- Replace SQLite/database.py usage with our async SQLAlchemy session and
models (calls, phone_numbers).
- Remove every loan / real-estate / business_type branch. The pipeline takes
a ready "system_prompt" string and a list of
tool definitions + a tool executor callback from outside (M7 will supply
them). For now pass a fixed test prompt.
- Routes: POST /api/calls/test (clinic_admin: call my number), WS
/api/voicelink/stream, POST /api/voicelink/webhook
(hook_key signed URLs, same as old code). Read audio format from the
VoiceLink "start" frame.
- phone_numbers table + owner screen: add DID, channels, assign to clinic,
inbound/outbound toggles. Per-clinic concurrency cap.
- calls table row for every call with status from webhooks.
- Keep the old tests' cases for g711 and media_bridge passing.
Done = clicking "Test call" in the CRM rings my phone and the AI speaks the
test prompt in Hinglish.
Module M6-B: Inbound admission and recording.
- Inbound stream: DID -> clinic lookup -> admit within concurrency -> same
pipeline with an "inbound test" prompt.
- Two-sided recording to S3 (key: clinic_id/yyyy/mm/call_id.wav), transcript
saved on calls.
- Watchdog: release slot if no webhook after ring timeout + 60 s. Socket
close = hangup (as in old code).
24 / 31\n\n## Source page 25\n\nM7: Healthcare AI brain (part A: prompt + tools, part B: guardrails)
Module M7-A: Prompt builder and tools.
- app/ai/prompts/master.md = Layer 1 (Hinglish, polite, short replies, one
question at a time, AI disclosure, never invent facts).
- app/ai/prompt_builder.py: build(clinic_id, call_type, lead_id) -> master +
clinic's agent_template(call_type) +
clinic_settings + lead info. Clinic data tables are NOT pasted in; only
small settings (name, agent name, offers, do_not_say).
- app/ai/tools/: implement the 12 tools from BLUEPRINT as thin wrappers over
M2/M3/M4 services, each with a JSON schema
for Gemini function calling, each scoped to the call's clinic_id, each
logged (tool, args, result, ms) on the call.
- If a tool finds nothing, return {"found": false} and the prompt tells the
AI to offer WhatsApp/transfer.
- Wire into the M6 pipeline. "Call this lead" button on the lead drawer
starts a new_lead call.
- Test file: 30 scripted Hinglish user turns (fee question, slot booking, for
my mother, busy, wrong number) run against the
tool layer with a mocked LLM to check correct tool + args.
Module M7-B: Healthcare guardrails.
- Red-flag detector (chest pain, breathlessness, unconscious, heavy bleeding,
stroke signs, suicidal talk) in prompt AND
a keyword check on the live transcript; on hit: flag_emergency -> say
emergency number, alert duty doctor, transfer.
- Medicine/dose/diagnosis questions -> fixed safe reply + callback.
- Caregiver flow: for_whom, relation, patient_age saved before qualification.
- transfer_to_human via VoiceLink transfer event (mark as UNVERIFIED until
tested live; fallback = callback task).
25 / 31\n\n## Source page 26\n\nM8: Post-call intelligence
Module M8: Post-call intelligence.
- Worker job on call end: transcript -> LLM (Gemini text, JSON mode) ->
summary (3 lines, Hinglish), extracted fields
(problem, since_when, previous_treatment, for_whom, relation, patient_age,
budget, timeline, objections, sentiment),
outcome (booked, interested, callback, not_interested, wrong_number,
emergency, no_answer), lead score hot/warm/cold with reason.
- Update lead stage + lead_events; create callback task if asked.
- Call detail page: audio player (S3 presigned URL), transcript with speaker
labels, summary, extracted fields, tools used.
- Calls list with filters (date, outcome, score, doctor, campaign).
- Dashboard cards: calls today, connected %, appointments booked by AI, hot
leads.
After M8 = Milestone A: Excel leads -> AI call -> slot booked -> summary in
CRM. Write a demo script in docs/DEMO.md.
M9: Queue and compliance
Module M9: Calling queue and compliance.
- call_jobs table + worker loop (FOR UPDATE SKIP LOCKED). Job types:
new_lead, callback, campaign (others added in M13).
- Before dialing: clinic active, wallet > 0 (stub until M14), inside clinic
calling window (Asia/Kolkata), number not in dnd_numbers,
attempts < max, per-clinic concurrency free, phone_number channel free.
- Retry rules (clinic setting): no_answer -> retry after 2 h, then next day
same time, max 3; busy -> 30 min; callback -> exact time.
Outside window -> move to next window start.
- Campaigns screen: pick leads by filter -> start / pause / stop, live
counters.
- "Call mat karo" outcome adds to dnd_numbers automatically.
26 / 31\n\n## Source page 27\n\nM10: Lead ingestion
Module M10: Lead ingestion (Tier 2 base).
- POST /api/hooks/{clinic_key}/lead (website/landing page; secret in header),
with field mapping per endpoint.
- Meta Lead Ads: webhook verify + leadgen event -> fetch lead via Graph API
with the clinic's page token (encrypted) ->
map form fields -> lead with source=meta, campaign, ad_id, form_id.
Settings screen to connect a page.
- Google Ads lead form webhook (google_key check) -> lead with source=google.
- Ingestion router: dedupe, specialty routing from campaign/form mapping,
then speed-to-lead: enqueue new_lead job to run
within 30 s if inside calling window (else next window).
- Source report: leads, connected, booked, visited by source/campaign.
M11: WhatsApp
Module M11: WhatsApp follow-ups.
- Provider adapter interface (send_template, send_text) with WhatsApp Cloud
API implementation; per-clinic phone_number_id + token (encrypted).
- message_templates: appointment_confirmation, clinic_location, reminder,
delay_notice, review_request, doctor_profile.
Store Meta template name + variables mapping. Approvals happen in Meta, not
here.
- send_whatsapp AI tool now really sends; also auto-send confirmation after
book_appointment.
- whatsapp_messages log with status webhooks (sent, delivered, read, failed).
Show on lead timeline.
- If WhatsApp is not configured: tool returns {"sent": false} and the AI says
the clinic will share details.
27 / 31\n\n## Source page 28\n\nM12: Inbound receptionist
Module M12: Inbound AI receptionist (flow 2).
- Inbound call -> identify caller by phone (existing patient? upcoming
appointment?) -> inbound template.
- Modes per clinic: always AI / only after hours / only when staff line busy
(setting).
- Handles: doctor availability, fees, address, booking, rescheduling existing
appointment, transfer during clinic hours.
- New caller -> creates lead with source=inbound_call,
consent_source=called_us.
- Missed/dropped inbound -> callback job in 5 min.
M13: Automation flows (part A: reminder + delay, part B: post-care + review +
recall)
Module M13-A: Reminder and delay broadcast.
- Scheduler creates reminder jobs N hours before each appointment (clinic
setting, default 3 h). Call uses reminder template:
confirm / reschedule / cancel; cancelled slot is freed and shown as
available.
- Delay broadcast: button on doctor's day view "Delay by X minutes" -> for
every remaining appointment that day,
WhatsApp first, AI call if not read in 10 min (setting); new suggested time
in the message. Respect concurrency.
Module M13-B: Post-care, review, recall.
- Post-care: services have a post_care_after_hours setting; job after the
visit; collects pain 1-10, fever, bleeding,
medicine taken; pain > 7 or bleeding or red flag -> urgent alert to duty
doctor (WhatsApp + SMS-like alert row) + task.
- Review: 2 h after visit, rating 1-5; 4-5 -> WhatsApp review_link; 1-3 ->
private complaint task for clinic manager.
- Recall: saved filters (e.g. last visit > 6 months, service = scaling) ->
campaign with recall template.
- Each flow can be switched on/off per clinic.
28 / 31\n\n## Source page 29\n\nM14: Wallet and billing
Module M14: Prepaid wallet.
- wallets, wallet_ledger (credit, debit, adjustment), price_plans (per-second
rate in paise, WhatsApp rate).
- On call end: charge = ceil(duration_sec) x rate; write ledger row once per
call (idempotent).
- Owner console: add credit manually with note (payment gateway later).
Clinic sees balance, ledger, usage by day.
- Balance <= 0: queue stops new calls, running calls finish; alert at low-
balance threshold.
- Owner cost report: our provider cost per call (Gemini + VoiceLink estimate)
vs clinic price = margin.
M15: Tier 1 / Tier 2 and feature toggles
Module M15: Public API, webhooks, Sheets, toggles.
- feature_flags per clinic: crm_ui, ads_ingestion, sheets_export, public_api,
inbound_ai, each automation flow.
- Public API v1 (API key per clinic, hashed): POST /v1/leads, POST /v1/calls,
GET /v1/calls/{id}. OpenAPI docs page.
- Outbound webhooks: call.completed (summary, extracted, outcome, recording
URL), appointment.booked; HMAC signature, retries.
- Google Sheets export: service account; append row per completed call to the
clinic's sheet.
- Tier presets: "API only", "Ads + Sheet", "Full CRM" set the toggles in one
click.
M16: Production go-live
Module M16: Production.
- Second environment clinicapp.bsgdigitalmedia.com (separate DB and S3
prefix/bucket, separate VoiceLink bot), deploy on tag.
- Error tracking (Sentry free tier), uptime check on /api/health, disk/CPU
alarm (CloudWatch).
- Restore test from backup (document steps in docs/RUNBOOK.md).
- Security pass: rate limit login and hooks, CORS only our domain, all
secrets in .env, dependency audit,
unscoped-query test across all routes, patient data delete request (DPDP)
endpoint.
- Load test: 5 parallel calls on staging.
29 / 31\n\n## Source page 30\n\nTesting and go-live checklist
Koi bhi doctor client live tabhi jaaye jab neeche ke sab box tick hon.
Coding shuru karne se pehle (aapke kaam)
Naya GitHub account + private repo Doc_CRM_AI_Calling
Naya AWS account, billing alert (jaise $30/month) set
bsgdigitalmedia.com ke DNS panel ka access (A record add karne ke liye)
VoiceLink se: is project ke liye alag client_id/bot, production API host, recording URL,
transfer support, channel count
Naya Google Cloud project (Vertex Gemini) + naya API key, purane project se alag
Ek demo clinic ka asli data: doctors, fees, timings, FAQ (Excel)
Ye doc export karke repo mein docs/BLUEPRINT.md ke roop mein rakhein
Har module ke baad
Tests + lint pass, output dekha
PROGRESS.md update hua
Staging pe khud 5 minute click karke dekha
Git commit + push
Pehle doctor client se pehle
30 test calls, alag customer bankar: gussa, confused, sirf fee poochne wala, "maa ke
liye", Bhojpuri/Hindi mix, busy, wrong number, emergency ("seene mein dard")
Har call mein fee/slot/address tool se aaya, AI ne kuch nahi banaya (call detail page pe
tools log check)
Emergency test: AI ne emergency number bola aur alert gaya
Dawa/dose sawal pe AI ne mana kiya
Clinic A ka user clinic B ka data nahi dekh sakta (test pass)
Calling window ke bahar koi call nahi gayi
Wallet zero pe calls ruk gayi
Doctor/clinic owner ne 5 recordings suni aur sign-off diya
Per-minute asli cost nikaali aur price fix kiya
30 / 31\n\n## Source page 31\n\nHar naye doctor client ka onboarding (2 din)
1. Onboarding form: clinic info, doctors, timings, fees, kya NAHI bolna, transfer aur
emergency number.
2. Data sheets upload: doctors, services, FAQ.
3. Template choose (default healthcare), settings bharein, WhatsApp templates
connect.
4. 20 test calls, phir clinic ko 5 recordings sunwayein.
5. Sign-off -> live, number assign, wallet credit.
31 / 31\n