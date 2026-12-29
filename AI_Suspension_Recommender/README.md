# AI Suspension Recommender

An explainable, safety-gated **Clinical Decision Support System (CDSS)** built with **Python** and **Streamlit** to help qualified healthcare professionals evaluate, compare, screen, and review pharmaceutical suspension products.

> **Clinical Safety Boundary:** This software is a **clinical decision-support tool**, not an autonomous prescribing system. It does **not** diagnose conditions, prescribe medications, calculate unverified patient doses, or replace licensed clinical judgment. All bundled sample datasets are clearly labeled **`DEMO`** records for software development and testing only.

---

## 1. Project Overview
The AI Suspension Recommender combines structured patient profile management, a normalized pharmaceutical suspension formulary, independent allergy/contraindication/drug-interaction screeners, a deterministic 12-step recommendation engine (with an extensible ML ranking hook), immutable professional review workflows, append-only audit logging, reporting (CSV/PDF), and an optional reference-grounded pharmaceutical assistant.

## 2. Problem Statement
Evaluating oral and other pharmaceutical suspensions for patients—especially pediatric or polypharmacy cases—requires checking multiple safety dimensions simultaneously (active ingredients, excipients, cross-reactive allergy groups, comorbidities, concurrent drug interactions, formulation constraints, and source freshness). Fragmented manual lookups risk overlooking excipient allergens, incomplete drug histories, or unverified product records.

## 3. Project Objectives
- Centralize patient clinical profiles and pharmaceutical suspension specifications with strong validation and access control.
- Enforce non-overridable **Hard Safety Gates** before any candidate ranking occurs.
- Never treat missing allergy, excipient, or drug-interaction data as proof of safety.
- Require authenticated, role-authorized professional sign-off with documented rationale.
- Provide reproducible explanations, reports, and immutable audit trails aligned with NDPA 2023 governance principles.

## 4. Application Features (11 Sidebar Modules)
1. **Dashboard** — Real-time KPIs & interactive Plotly visualizations computed from live DB records.
2. **Patient Management** — Encrypted identifiers/notes, masked technician views, 3-state allergy assessment, conditions, medications, session history.
3. **Pharmaceutical Database** — Search, filter, 2–4 product side-by-side compare, soft-deactivation safeguards, dry-run CSV import.
4. **Suspension Recommendation** — 12-step safety-gated evaluation engine with explainable score breakdowns and segregated excluded candidates.
5. **Allergy Checker** — Standalone 4-state allergy/excipient/synonym screener.
6. **Drug Interaction Checker** — Canonical pairwise lookup emitting explicit uncertainty warnings when DB coverage is absent.
7. **Clinical Review** — Immutable approval/rejection/more-info queue locked against unauthorized roles and terminal overwrites.
8. **Reports** — 7 governed reports with formula-safe CSV and pure-Python ReportLab PDF exports.
9. **Audit Logs** — Append-only, PHI-scrubbed trail protected by database triggers.
10. **AI Pharmaceutical Assistant** — Optional local reference-grounded assistant refusing diagnosis/prescribing/dosing queries.
11. **Settings** — Admin user creation, unvalidated baseline ranking weights view, encryption/database health check.

## 5. Technology Stack
| Component | Technology |
|---|---|
| Language | Python 3.11+ |
| Web UI | Streamlit (multipage native components) |
| Data / Numerics | Pandas, NumPy |
| ML (Extensible) | Scikit-learn (TF-IDF + cosine similarity plugin) |
| Database / ORM | SQLite (dev) / PostgreSQL (prod) via SQLAlchemy 2.x + Alembic |
| Validation | Pydantic v2 |
| Charts / Reports | Plotly, ReportLab (PDF), CSV |
| Security | Argon2id (`argon2-cffi`), Fernet (`cryptography`), RBAC |
| Testing | Pytest, `pytest-cov` |

## 6. System Architecture
Layered modular architecture keeping all domain, safety, and workflow code **free of Streamlit imports** so Pytest tests execute directly against pure Python services:
`app.py` / `pages/` → `ui/` → `modules/` → `database/` → SQLite / PostgreSQL.

See [`docs/system_architecture.md`](docs/system_architecture.md).

## 7. Installation Instructions
```bash
cd AI_Suspension_Recommender
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Paste the generated key into APP_ENCRYPTION_KEY in .env
```

## 8. Project Folder Structure
```text
AI_Suspension_Recommender/
├── app.py
├── requirements.txt
├── .gitignore
├── .env.example
├── .streamlit/config.toml
├── config/settings.py
├── database/
│   ├── connection.py
│   ├── models.py                  # 16 normalized SQLAlchemy 2.x tables
│   ├── database_manager.py
│   └── migrations/                # Alembic version-controlled schema
├── modules/
│   ├── authentication.py
│   ├── audit_logger.py
│   ├── patient_manager.py
│   ├── pharmaceutical_manager.py
│   ├── safety_checker.py
│   ├── interaction_checker.py
│   ├── contraindication_checker.py
│   ├── explanation_engine.py
│   ├── recommendation_engine.py
│   ├── clinical_workflow.py
│   ├── dashboard_service.py
│   ├── report_generator.py
│   └── ai_assistant.py
├── ui/
│   ├── context.py
│   └── components.py
├── pages/                         # 1_Dashboard.py ... 11_Settings.py
├── data/
│   ├── allergen_synonyms.json
│   ├── formulary_template.csv
│   ├── interaction_template.csv
│   └── synthetic_patients.csv
├── utils/
│   ├── helpers.py
│   ├── logging_config.py
│   ├── security.py
│   └── validators.py
├── tests/                         # Unit, integration & 10 UAT scenario tests
└── docs/                          # Full technical & clinical safety documentation
```

## 9. How to Run the Application
```bash
alembic -c database/migrations/alembic.ini upgrade head
streamlit run app.py
```
On first launch (when zero users exist), create the initial **Administrator** account through the inline bootstrap form. Afterwards, sign in and optionally click **Load Sample DEMO Formulary & Interaction Templates** inside **Pharmaceutical Database → CSV Import & Demo Seed** for development exploration.

## 10. How the Recommendation Engine Works
Executes 12 deterministic steps separating **eligibility & Hard Safety Gates** from **ranking**. Products triggering a confirmed allergy match or absolute contraindication are placed in `EXCLUDED` with `rank_position = None` and `total_score = None`. Only non-excluded items receive an explainable weighted score (`UNVALIDATED_DEV_DEFAULT` until signed off by clinical experts). See [`docs/algorithm_documentation.md`](docs/algorithm_documentation.md).

## 11. How the Safety Checker Works
Implements the mandatory 4-state allergy taxonomy (`CONFIRMED_INGREDIENT_MATCH`, `POTENTIAL_INGREDIENT_MATCH`, `INFORMATION_UNAVAILABLE`, `NO_DOCUMENTED_MATCH`) checking APIs, excipients, synonyms, and chemical tokens. Missing allergy documentation or incomplete excipient records always yield `INFORMATION_UNAVAILABLE`.

## 12. Database Design
16 normalized tables with PKs, FKs, unique constraints, safety `CHECK` constraints, canonical drug-pair ordering, and SQLite append-only immutability triggers on `audit_logs` and `clinical_reviews`. See [`docs/database_documentation.md`](docs/database_documentation.md).

## 13. Testing Instructions
```bash
pytest -v --cov=config --cov=database --cov=modules --cov=utils
```
See [`docs/testing_documentation.md`](docs/testing_documentation.md) for all 10 synthetic UAT scenarios.

## 14. Deployment Instructions
See [`docs/deployment_guide.md`](docs/deployment_guide.md). **Important:** SQLite is for local development/testing only; configure an external managed PostgreSQL `DATABASE_URL` in Streamlit Secrets before production deployment.

## 15. Security Considerations
- Argon2id password hashing + account lockout after repeated failures + constant-time dummy verification.
- Field-level Fernet encryption for sensitive patient display identifiers, clinical history, notes, and license numbers.
- Strictly parameterized SQLAlchemy ORM queries, formula-injection-safe CSV exports, RBAC enforcement in both UI and domain services, and PHI-scrubbed append-only audit logs.

## 16. Clinical Limitations
See [`docs/clinical_safety_limitations.md`](docs/clinical_safety_limitations.md). Passing software tests **does not** establish clinical safety, efficacy, or regulatory clearance.

## 17. Future Improvements
- Licensed pharmaceutical formulary & interaction API integration (e.g., NAFDAC/institutional datasets).
- Prospective clinician-approved weighting profiles and blinded concordance validation before activating ML ranking.
- Automated PostgreSQL backups, SSO/OIDC enterprise authentication, and RAG over licensed reference monographs.
