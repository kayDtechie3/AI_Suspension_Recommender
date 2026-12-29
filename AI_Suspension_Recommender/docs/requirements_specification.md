# Software Requirements Specification (Summary & Traceability)

This document maps Phase 1 SRS requirements directly to implemented modules and test suites.

| SRS Module | Requirement Area | Implementing Files | Verification Tests |
|---|---|---|---|
| FR-AUTH | Argon2id auth, lockout, session expiry, 5-role RBAC | `modules/authentication.py`, `app.py`, `pages/11_Settings.py` | `tests/test_authentication.py` |
| FR-DASH | Live DB KPIs & Plotly visualizations | `modules/dashboard_service.py`, `pages/1_Dashboard.py` | `tests/test_reporting_and_assistant.py` |
| FR-PAT | Encrypted patient records, masked technician views, allergy status | `modules/patient_manager.py`, `pages/2_Patient_Management.py` | `tests/test_patient_manager.py` |
| FR-PHARM | Formulary CRUD, compare 2–4, soft-deactivate, CSV dry-run/import | `modules/pharmaceutical_manager.py`, `pages/3_Pharmaceutical_Database.py` | `tests/test_pharmaceutical_manager.py` |
| FR-REC | 12-step engine, Hard Safety Gate, pluggable rankers | `modules/recommendation_engine.py`, `pages/4_Suspension_Recommendation.py` | `tests/test_recommendation_engine.py` |
| FR-ALG | 4-state allergy/excipient/synonym screening | `modules/safety_checker.py`, `pages/5_Allergy_Checker.py` | `tests/test_safety_checker.py` |
| FR-INT | Canonical pairwise lookup + coverage-gap warning | `modules/interaction_checker.py`, `pages/6_Interaction_Checker.py` | `tests/test_interaction_checker.py` |
| FR-CDSS | Clinical review queue, terminal states, no auto-approval | `modules/clinical_workflow.py`, `pages/7_Clinical_Review.py` | `tests/test_clinical_workflow.py` (UAT 1–10) |
| FR-EXP | Structured clinician-facing explanations | `modules/explanation_engine.py` | `tests/test_recommendation_engine.py` |
| FR-REP/AUD | 7 CSV/PDF reports + append-only PHI-scrubbed audit logs | `modules/report_generator.py`, `modules/audit_logger.py`, `pages/8_Reports.py`, `pages/9_Audit_Logs.py` | `tests/test_reporting_and_assistant.py`, `tests/test_database.py` |
| FR-AI | Optional guarded reference-grounded assistant | `modules/ai_assistant.py`, `pages/10_AI_Assistant.py` | `tests/test_reporting_and_assistant.py` |
