# Production Runbook (`clinicapp.bsgdigitalmedia.com`)

## 1. Environment Isolation
- Production runs on a separate EC2 instance (`ap-south-1`) using `infra/docker-compose.prod.yml` and `infra/.env.prod` (never committed).
- Dedicated PostgreSQL 16 database (`doccrm_prod`), dedicated private AWS S3 bucket/prefix, and a separate VoiceLink bot & DID pool from staging.
- CORS is restricted via `CORS_ORIGINS=https://clinicapp.bsgdigitalmedia.com`.

## 2. Tag-Based Deployment
1. Merge verified module branches into `main`.
2. Tag the release (`git tag vX.Y.Z && git push origin vX.Y.Z`).
3. GitHub Actions (`.github/workflows/deploy-prod.yml`) deploys on tag `v*`:
   - Pulls code, builds `infra/docker-compose.prod.yml` images.
   - Runs `alembic upgrade head` and `alembic check`.
   - Verifies `GET https://clinicapp.bsgdigitalmedia.com/api/health` returns `200 {"status":"ok"}`.

## 3. Monitoring & Alerts
- **Uptime check**: External probe on `GET /api/health` every 60s.
- **Error tracking**: Set `SENTRY_DSN` in `.env.prod` (`sentry-sdk` optional hook in `app/main.py`).
- **CloudWatch alarms**: Disk usage > 80%, CPU > 80% for 5 min, AWS billing alert ($30/month).

## 4. PostgreSQL Backup & Restore Test
### Daily Backup
```bash
docker compose -f infra/docker-compose.prod.yml exec -T postgres \
  pg_dump -U doccrm -Fc doccrm > /var/backups/doccrm_$(date +%F).dump
```
Upload encrypted dump to private S3 backup bucket (`aws s3 cp ... --sse aws:kms`).

### Restore Verification (run on staging or scratch DB)
```bash
createdb -U doccrm doccrm_restore_test
pg_restore -U doccrm -d doccrm_restore_test --no-owner /var/backups/doccrm_YYYY-MM-DD.dump
psql -U doccrm -d doccrm_restore_test -c "SELECT count(*) FROM clinics;"
dropdb -U doccrm doccrm_restore_test
```

## 5. Patient Data Deletion (DPDP Request)
- `POST /api/clinic/patients/{patient_id}/delete-request` (`clinic_admin`, CSRF) anonymizes `patients` PII, notes, and call transcripts/summaries, cancels pending `call_jobs`, sets `opted_out=True, dnd=True`, and records an `AuditLog` entry.
