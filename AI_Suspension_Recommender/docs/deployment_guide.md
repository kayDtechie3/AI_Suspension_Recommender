# Deployment Guide (GitHub & Streamlit Community Cloud)

## 1. Critical Production Warning
**Do NOT rely on local SQLite on Streamlit Community Cloud.** Streamlit Cloud containers use an ephemeral filesystem that resets on redeploys and restarts. For any persistent or production deployment, connect a managed PostgreSQL database.

## 2. Step-by-Step Deployment Workflow
1. Complete all local unit & integration tests (`pytest -v`).
2. Verify `.gitignore` excludes `.env`, `.streamlit/secrets.toml`, `*.db`, and `logs/`.
3. Push `AI_Suspension_Recommender/` to a **private** GitHub repository (if handling sensitive workflows).
4. Provision a managed PostgreSQL database (TLS required) and run:
   ```bash
   DATABASE_URL="postgresql+psycopg://..." alembic -c database/migrations/alembic.ini upgrade head
   ```
5. In Streamlit Community Cloud:
   - Connect GitHub repository & select branch.
   - Set **Main file path** to `app.py` (or `AI_Suspension_Recommender/app.py` if repo root wraps it).
   - Open **Advanced Settings → Secrets** and configure:
     ```toml
     ENVIRONMENT = "production"
     DATABASE_URL = "postgresql+psycopg://USER:PASS@HOST:5432/DBNAME?sslmode=require"
     APP_ENCRYPTION_KEY = "<generated-fernet-key>"
     SESSION_TIMEOUT_MINUTES = "30"
     MAX_FAILED_LOGIN_ATTEMPTS = "5"
     LOCKOUT_DURATION_MINUTES = "15"
     ENABLE_DEMO_DATA_BANNER = "true"
     AI_ASSISTANT_ENABLED = "false"
     ```
6. Launch, complete first-run Administrator bootstrap immediately, verify DB health in **Settings**, and test backup restoration.

## 3. Backups & Recovery
- Schedule daily encrypted automated snapshots on your managed PostgreSQL provider with point-in-time recovery.
- Store `APP_ENCRYPTION_KEY` separately in a secure secret vault; losing this key renders encrypted patient fields permanently unreadable.
- Run quarterly restore drills into a staging environment.

## 4. Production Startup Guards
`config/settings.py` intentionally blocks startup when `ENVIRONMENT=production` if:
- `APP_ENCRYPTION_KEY` is missing,
- `DATABASE_URL` points to SQLite, or
- `weights_clinically_validated` is `False`.
