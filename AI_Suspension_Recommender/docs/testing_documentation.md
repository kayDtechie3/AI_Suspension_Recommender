# Testing & QA Documentation

## 1. Test Suite Overview
| File | Scope |
|---|---|
| `tests/test_database.py` | All 16 tables, FKs, `EXCLUDED` check constraint, canonical interaction order, immutable triggers |
| `tests/test_authentication.py` | Argon2id hashing, password policy, bootstrap lock, account lockout, session expiry, RBAC, Fernet encryption, audit scrubbing |
| `tests/test_patient_manager.py` | Registration, encryption, soft duplicates, masked technician view, allergy/condition/medication lifecycle |
| `tests/test_pharmaceutical_manager.py` | CSV import dry-run/commit, verify-safety rule, 2–4 compare, soft-deactivation delete guard |
| `tests/test_safety_checker.py` | 4-state precedence, exact/excipient/synonym matching, `UNKNOWN`/incomplete -> `INFORMATION_UNAVAILABLE` |
| `tests/test_interaction_checker.py` | Canonical pair lookup, high-severity flagging, DB coverage gaps, contraindication `ABSOLUTE` vs `RELATIVE` |
| `tests/test_recommendation_engine.py` | Hard Safety Gate invariants, missing-info halt, pluggable TF-IDF ranker |
| `tests/test_clinical_workflow.py` | All 10 mandatory UAT scenarios |
| `tests/test_reporting_and_assistant.py` | All 7 reports, RBAC, CSV formula escaping, PDF bytes, live KPIs, AI Assistant guardrails |

## 2. Running Automated Tests
```bash
cd AI_Suspension_Recommender
pytest -v --cov=config --cov=database --cov=modules --cov=utils --cov-report=term-missing
```

## 3. Mandatory UAT Scenario Matrix (`tests/test_clinical_workflow.py`)
| # | Scenario | Automated Test | Key Expected Outcome |
|---|---|---|---|
| 1 | No documented allergies (`NONE_VERIFIED`) | `test_uat_scenario_1_no_documented_allergies` | `NO_DOCUMENTED_MATCH` on complete product |
| 2 | Matching API/excipient allergy | `test_uat_scenario_2_matching_ingredient_allergy` | Product placed in `EXCLUDED`, absent from ranked |
| 3 | Multiple current medications | `test_uat_scenario_3_multiple_current_medications` | Interactions found + coverage gap flagged |
| 4 | Relevant contraindication | `test_uat_scenario_4_relevant_contraindication` | `ABSOLUTE` contraindication excluded |
| 5 | Missing clinical information | `test_uat_scenario_5_missing_clinical_information` | Halts with `MissingClinicalInfoError` |
| 6 | No eligible product | `test_uat_scenario_6_no_eligible_product` | Empty list + transparent warning |
| 7 | Multiple eligible products | `test_uat_scenario_7_multiple_eligible_products_ranked` | Deterministic sequential ranks `1..N` |
| 8 | Incomplete interaction DB | `test_uat_scenario_8_incomplete_interaction_database` | Emits `INTERACTION_DATA_INSUFFICIENT` |
| 9 | Unauthorized approval attempt | `test_uat_scenario_9_unauthorized_approval_denied_and_audited` | Raises `AuthorizationError` + logs `DENIED` |
| 10 | Professional reviews & rejects | `test_uat_scenario_10_professional_reviews_and_rejects` | Blocks excluded approval; terminal rejection locked |

> **Important:** Passing software tests verifies specification conformance only and **does not** prove clinical safety or effectiveness.
