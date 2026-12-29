# Database Documentation

## 1. Schema Overview (16 Normalized Tables)
Defined in `database/models.py` and versioned via Alembic (`database/migrations/versions/0001_initial_schema.py`):

1. `users` — RBAC accounts, Argon2id hashes, lockout counters, encrypted license numbers.
2. `patients` — Unique `patient_code`, encrypted display name/history/notes, explicit 3-state `allergy_assessment_status`, weight/age check constraints.
3. `patient_allergies` — Normalized allergen names, type (`API`/`EXCIPIENT`/`CLASS`/`OTHER`), active flag.
4. `patient_conditions` — Active/resolved medical conditions.
5. `patient_medications` — Active and historical medication entries.
6. `pharmaceutical_products` — Suspension catalog with `verification_status` (`verified`/`unverified`/`demo`), `product_status`, and `excipient_data_complete` flag.
7. `product_ingredients` — Structured APIs, excipients, and allergen tags.
8. `pharmaceutical_indications` — Normalized indications with provenance.
9. `contraindications` — `ABSOLUTE` / `RELATIVE` condition rules.
10. `drug_interactions` — Canonical alphabetically ordered `(drug_a_normalized <= drug_b_normalized)` pairs with source-defined severities.
11. `recommendation_sessions` — Immutable input snapshot, algorithm/weight versions, review status.
12. `recommendation_results` — Enforces `CHECK (eligibility_status != 'EXCLUDED' OR (rank_position IS NULL AND total_score IS NULL))`.
13. `allergy_screening_results` — Persistent 4-state screening findings.
14. `interaction_screening_results` — Persistent pairwise findings & coverage gaps.
15. `clinical_reviews` — **Append-only** professional review decisions with mandatory rationale.
16. `audit_logs` — **Append-only** PHI-scrubbed event trail.

## 2. Database Hardening
- SQLite connections enable `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and `PRAGMA busy_timeout = 5000`.
- Append-only triggers (`trg_audit_logs_no_update`, `trg_audit_logs_no_delete`, `trg_clinical_reviews_no_update`, `trg_clinical_reviews_no_delete`) block tampering at the database level on SQLite.

## 3. Running Migrations
```bash
alembic -c database/migrations/alembic.ini upgrade head
alembic -c database/migrations/alembic.ini revision --autogenerate -m "describe_change"
```

## 4. Switching from SQLite to PostgreSQL (Production)
1. Install driver (`psycopg[binary]`).
2. Set `DATABASE_URL=postgresql+psycopg://user:pass@host:5432/dbname?sslmode=require` in Streamlit Secrets or `.env`.
3. Run `alembic -c database/migrations/alembic.ini upgrade head`.
4. Grant restricted DB role privileges (`INSERT, SELECT` only on `audit_logs` and `clinical_reviews`).
