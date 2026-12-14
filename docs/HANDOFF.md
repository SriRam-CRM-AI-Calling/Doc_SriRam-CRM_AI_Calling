# Handoff

## Current state
M0 implementation and reviewer follow-ups are verified and committed locally on branch codex/m0-repo-bootstrap in the new folder DOC_CRM_AI_Calling. Do not edit or push the source repository. The new repo contains the plan, backend health API, frontend health page, Compose scaffolding, docs and copied-but-unwired voice modules. The local Compose stack is running on loopback ports 8001, 5433 and 5173; API health returns `ok`, frontend responds HTTP 200 and the Alembic upgrade completed.

## How to resume
Read AGENTS.md, docs/BLUEPRINT.md, docs/PROGRESS.md and docs/tasks/T-001.md. Connect GitHub, create the requested private repository and push branch codex/m0-repo-bootstrap. Then start M1 tenancy/auth as a separate module/session.

## Next step
Connect GitHub to finish the private-repo push; M0 is otherwise complete locally. Start M1 tenancy/auth as a separate module/session.

## Open items
- User requested LLM, JEV and CDM in the calling flow; JEV and CDM are undefined in the PDF/code and need clarification before M6/M7.
- No VoiceLink credentials, project-specific Vertex identity, AWS account/bucket, GitHub remote, domain/DNS, or private test data have been added.
- The source security-audit instructions require exact scope, usage estimate and explicit approval before the Cloudflare audit skill runs. No audit has run.
- This environment does not expose the requested security-audit skill/plugin. M0 has no clinic-data routes to probe; revisit before later security review.
- Source security.py is Vobiz-oriented and is not Fernet encryption; it remains isolated and unwired.
- Production must not depend on the developer workstation; local Compose is optional dev-only. Supabase Mumbai PostgreSQL is being evaluated but is not selected or provisioned.
