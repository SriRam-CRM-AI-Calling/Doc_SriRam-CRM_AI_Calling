# AI Calling Model Architecture: LLM, Decision Models (Jev / Clef), and Extraction Models (CDM / Clairic)

This document records the verified role separation and safety rules for AI calling in `Doc_CRM_AI_Calling` so any developer or AI assistant implementing M6–M8+ uses them consistently.

## 1. Three-Role Separation ("System One" + Dialogue LLM)

Voice calling separates **speaking**, **routing decisions**, and **structured data extraction**:

| Role | Model / Family | Job | Never Does |
|---|---|---|---|
| **Dialogue (Mouth)** | LLM (Gemini Live on Vertex AI in v1) | Speaks Hinglish/Hindi/English naturally, asks one question at a time, explains/confirms | Never invent doctor names, fees, or slots; never diagnose or prescribe |
| **Decision (Routing)** | **Jev** (TypeSafe "System One model") or **Clef** (Cloudflare) | Classifies discrete call states / intent / yes-no / escalation confidence (e.g. speak vs. wait, confirmed vs. unsure, escalate to human) | Never speaks to the patient; never writes free-form prose |
| **Extraction (Ears + Hands)** | **CDM** (ScaleDown Constrained Decoding Model — Extract) or **Clairic** / **Clairic-flash** (Cloudflare) | Extracts typed fields into a strict JSON schema from transcript/text (`name`, `city`, `date`, `time`, `doctor`, `for_whom`, `relation`, `patient_age`, `consent`) | Never speaks to the patient; never replaces DB validation |

## 2. Critical Engineering & Safety Rules

1. **Schema format != factual correctness**:
   - Constrained decoding / extraction guarantees valid JSON types, **not** that the extracted value is accurate or understood correctly.
   - All extracted values (`doctor`, `date`, `slot`, `consent`, `fee`) **must** be verified against PostgreSQL and M2/M3/M4 services (`find_slots`, `book_appointment`, `clinic_settings`) before committing any CRM or appointment state.
2. **Confidence routing must be calibrated**:
   - Model confidence scores are not correctness guarantees. Thresholds (e.g. auto-proceed vs. ask confirmation vs. transfer to reception) must be evaluated on representative Hindi/Hinglish/English call transcripts before enabling auto-routing.
   - Low-confidence or conflicting extractions must trigger a verbal confirmation turn or human/reception callback.
3. **Healthcare guardrails override all model outputs**:
   - Red-flag symptoms (chest pain, breathlessness, unconsciousness, heavy bleeding, stroke signs, suicidal talk) bypass normal flow and immediately trigger `flag_emergency` (`112` + clinic instructions + escalation).
   - Diagnosis, report interpretation, and medicine/dose questions receive the fixed safe reply and a callback task.
4. **Latency & pricing claims**:
   - Vendor-reported latency (e.g. Clairic-flash 155 ms median on fresh text fields) and cost multipliers (e.g. CDM/Clairic token pricing) apply only to isolated extraction calls, not full end-to-end voice calls (which include STT, network, decision, LLM, and TTS). Always benchmark on real clinic call recordings.

## 3. Integration Pattern in This Codebase

- **v1 baseline (M6–M8)**: VoiceLink media WebSocket + Gemini Live on Vertex AI handles real-time speech + tool calling (`backend/app/ai/tools/`), while M8 runs post-call structured extraction.
- **Optional System-1 sidecar interfaces**: Decision (`DecisionClassifier`) and extraction (`StructuredExtractor`) interfaces should remain vendor-agnostic so ScaleDown CDM Extract, Cloudflare Clairic-flash (Apache-2.0 open weights or Workers AI), or Jev/Clef can be plugged in behind feature flags without changing CRM or appointment services.
