# Contributing Guidelines

1. **No Real Patient Data:** Never commit real patient names, identifiers, clinical histories, or uploaded CSVs containing PHI. Use only clearly labeled synthetic records (`DEMO`).
2. **No Secrets:** Never commit `.env`, `.streamlit/secrets.toml`, encryption keys, database credentials, or API keys.
3. **Clinical Safety Rules:** Never bypass Hard Safety Gates, remove `INFORMATION_UNAVAILABLE` / `INTERACTION_DATA_INSUFFICIENT` warnings, or mark invented/unverified drug data as `verified`.
4. **Database Changes:** Always add an Alembic migration under `database/migrations/versions/` when changing `database/models.py`.
5. **Testing:** Run `pytest -v` locally and ensure all safety and RBAC tests pass before opening a pull request.
