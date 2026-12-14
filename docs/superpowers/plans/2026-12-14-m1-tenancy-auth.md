# M1 implementation plan

1. Add schema models and additive Alembic revision for clinics, users, memberships, audit log and refresh sessions.
2. Add Argon2 hashing and signed, scoped cookie authentication with server-side membership/clinic checks.
3. Add owner and clinic-admin APIs with tenant-filtered queries and audit rows.
4. Add an environment-driven, idempotent demo seed without committed passwords.
5. Build role-aware login, owner and clinic UI against those APIs.
6. Verify cross-clinic 404, role denial, cookie lifecycle, migration, lint and frontend build; update handoff and commit.
