# System Architecture Documentation

## 1. Architectural Style
Layered, modular monolith separating presentation, security/cross-cutting concerns, workflow orchestration, pure-Python domain engines, and persistence.

```text
Streamlit UI (app.py, pages/1..11, ui/)
        │
        ▼
Orchestration Layer (clinical_workflow.py, dashboard_service.py, report_generator.py, ai_assistant.py)
        │
        ▼
Domain & Safety Engines (patient_manager.py, pharmaceutical_manager.py,
                         safety_checker.py, interaction_checker.py,
                         contraindication_checker.py, explanation_engine.py,
                         recommendation_engine.py [BaseRanker Strategy])
        │
        ▼
Security & Cross-Cutting (authentication.py, audit_logger.py, security.py, validators.py, logging_config.py)
        │
        ▼
Data Access (database/connection.py, database/models.py, database/database_manager.py, Alembic migrations)
        │
        ▼
Persistence (SQLite in dev/test · Managed PostgreSQL in production)
```

## 2. Key Design Principles
- **UI-Independent Domain Logic:** Zero `streamlit` imports inside `modules/`, `database/`, `config/`, or `utils/` enable fast headless Pytest execution and clean future API wrapping (e.g., FastAPI).
- **Hard Safety Gate Isolation:** `RecommendationEngine` enforces clinical exclusion rules before invoking any `BaseRanker` implementation.
- **Transactional Atomicity:** `ClinicalWorkflow.run_recommendation_session` persists session, results, allergy screenings, interaction screenings, and audit events in one database transaction.
- **Process-Level Caching:** `ui/context.py` initializes `AppContainer` once via `@st.cache_resource` so session tokens and database pools remain consistent across multipage navigation.
- **Data Portability:** Switching from SQLite to PostgreSQL requires updating only `DATABASE_URL` and running Alembic migrations.
