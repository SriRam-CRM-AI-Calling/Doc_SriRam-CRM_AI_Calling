# AWS Staging Deploy Guide (`clinicapp-qa.bsgdigitalmedia.com`)

This guide covers the manual AWS console, DNS, and EC2 setup steps for M5 staging. Everything in `infra/` and `.github/workflows/deploy-staging.yml` is already wired for these steps.

## 1. Private S3 Bucket & IAM Role/User (`ap-south-1`)
1. Open **AWS Console → S3 → Create bucket** in **Asia Pacific (Mumbai) `ap-south-1`**.
   - Example bucket name: `doccrm-staging-artifacts-ap-south-1` (must be globally unique).
   - Keep **Block all public access** enabled.
   - Enable **Default encryption** (SSE-S3 / AES-256) and **Bucket Versioning**.
2. Add a 14-day lifecycle rule for database backups:
   - **Management → Create lifecycle rule** → prefix `backups/postgres/` → **Expire current versions of objects** after **14 days**.
3. Open **IAM → Policies → Create policy** (JSON), paste `infra/iam/s3-backup-policy.json`, and replace `REPLACE_WITH_PRIVATE_S3_BUCKET` with your bucket name.
4. Attach that policy to an **IAM Role** attached to the EC2 instance (recommended, no static AWS keys on disk) or a dedicated IAM user.

## 2. EC2 Instance & Security Group (`ap-south-1`)
1. Open **EC2 → Launch instance** in `ap-south-1`:
   - **OS**: Ubuntu Server 24.04 LTS
   - **Instance type**: `t3.medium` (30 GB gp3 EBS root volume)
   - **Key pair**: create or select your SSH `.pem` key
   - **Security group** inbound rules:
     - `22` (SSH): **My IP** only
     - `80` (HTTP): `0.0.0.0/0` (for Let's Encrypt ACME + HTTPS redirect)
     - `443` (HTTPS): `0.0.0.0/0`
2. Open **EC2 → Elastic IPs → Allocate Elastic IP address** → **Associate** it with the staging EC2 instance.

## 3. DNS Record
At your DNS provider for `bsgdigitalmedia.com`, add an **A record**:
- **Host / Name**: `clinicapp-qa`
- **Value**: `<YOUR_ELASTIC_IP>`
- **TTL**: `300`

Verify DNS resolution before starting Caddy: `dig +short clinicapp-qa.bsgdigitalmedia.com`

## 4. Bootstrap EC2 Server
SSH into the server (`ssh -i your-key.pem ubuntu@<ELASTIC_IP>`) and run:
```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 awscli git
sudo usermod -aG docker ubuntu
# Log out and back in so docker group applies

sudo mkdir -p /opt/doccrm && sudo chown ubuntu:ubuntu /opt/doccrm
git clone <YOUR_PRIVATE_GITHUB_REPO_URL> /opt/doccrm
cd /opt/doccrm

cp infra/.env.example infra/.env
chmod 600 infra/.env
```
Before starting containers, replace the development values in `infra/.env`: set `ENVIRONMENT=staging`, `APP_DOMAIN=clinicapp-qa.bsgdigitalmedia.com`, `PUBLIC_BASE_URL=https://clinicapp-qa.bsgdigitalmedia.com`, `CORS_ORIGINS=https://clinicapp-qa.bsgdigitalmedia.com`, and the credentials below. Never use the example database password on EC2.

Generate strong secrets and fill `infra/.env`:
- `JWT_SECRET`: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
- `ENCRYPTION_KEY`: `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
- `POSTGRES_PASSWORD`: strong random password
- `AWS_S3_BUCKET`: your private S3 bucket name

Start the stack, run migrations, and seed the demo clinic + users:
```bash
docker compose --env-file infra/.env -f infra/docker-compose.prod.yml up -d --build
docker compose --env-file infra/.env -f infra/docker-compose.prod.yml exec -T api python -m alembic -c alembic.ini upgrade head

SEED_OWNER_EMAIL="owner@yourdomain.com" \
SEED_OWNER_PASSWORD="REPLACE_STRONG_PASSWORD" \
SEED_ADMIN_EMAIL="admin@yourdomain.com" \
SEED_ADMIN_PASSWORD="REPLACE_STRONG_PASSWORD" \
SEED_RECEPTIONIST_EMAIL="reception@yourdomain.com" \
SEED_RECEPTIONIST_PASSWORD="REPLACE_STRONG_PASSWORD" \
docker compose --env-file infra/.env -f infra/docker-compose.prod.yml run --rm \
  -e SEED_OWNER_EMAIL -e SEED_OWNER_PASSWORD \
  -e SEED_ADMIN_EMAIL -e SEED_ADMIN_PASSWORD \
  -e SEED_RECEPTIONIST_EMAIL -e SEED_RECEPTIONIST_PASSWORD \
  api python -m app.seed
```

## 5. Nightly `pg_dump` to S3 (14-day retention)
Make the backup script executable and add a nightly cron job (`02:30 UTC` / `08:00 IST`):
```bash
chmod +x /opt/doccrm/infra/scripts/backup_pg_to_s3.sh
(crontab -l 2>/dev/null; echo "30 2 * * * /opt/doccrm/infra/scripts/backup_pg_to_s3.sh >> /var/log/doccrm-backup.log 2>&1") | crontab -
```

## 6. GitHub Actions Auto-Deploy
In your GitHub repository **Settings → Secrets and variables → Actions**, add:
- `STAGING_HOST`: `<YOUR_ELASTIC_IP>`
- `STAGING_USER`: `ubuntu`
- `STAGING_SSH_KEY`: private SSH key allowed to log into `ubuntu@<ELASTIC_IP>`

Every push to `main` will run backend/frontend tests and then deploy + migrate on staging.
Verify login at `https://clinicapp-qa.bsgdigitalmedia.com`.
