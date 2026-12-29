"""Phase 2 tests for the 16-table schema, constraints, and immutable triggers."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database.database_manager import DatabaseManager
from database.models import (
    AuditLog,
    ClinicalReview,
    DrugInteraction,
    Patient,
    PharmaceuticalProduct,
    RecommendationResult,
    RecommendationSession,
    User,
)

EXPECTED_TABLES = sorted(
    [
        "allergy_screening_results",
        "audit_logs",
        "clinical_reviews",
        "contraindications",
        "drug_interactions",
        "interaction_screening_results",
        "patient_allergies",
        "patient_conditions",
        "patient_medications",
        "patients",
        "pharmaceutical_indications",
        "pharmaceutical_products",
        "product_ingredients",
        "recommendation_results",
        "recommendation_sessions",
        "users",
    ]
)


def _make_user(username: str = "pharm1", role: str = "PHARMACIST") -> User:
    return User(
        username=username,
        email=f"{username}@example.org",
        password_hash="placeholder-hash-for-db-test",
        full_name="Test User",
        role=role,
    )


def test_all_16_tables_created(db_manager: DatabaseManager) -> None:
    assert db_manager.list_tables() == EXPECTED_TABLES
    health = db_manager.health_check()
    assert health["status"] == "ok"
    assert health["table_count"] == 16


def test_foreign_key_enforcement(db_manager: DatabaseManager) -> None:
    with pytest.raises(IntegrityError):
        with db_manager.session() as session:
            session.add(
                Patient(
                    patient_code="PAT-BAD-FK",
                    display_name_enc="enc:v1:sample",
                    created_by=999999,
                )
            )


def test_excluded_recommendation_cannot_carry_rank_or_score(
    db_manager: DatabaseManager,
) -> None:
    with db_manager.session() as session:
        user = _make_user()
        session.add(user)
        session.flush()

        patient = Patient(
            patient_code="PAT-001",
            display_name_enc="enc:v1:sample",
            created_by=user.id,
        )
        product = PharmaceuticalProduct(
            product_code="PROD-001",
            generic_name="Sample Suspension",
            brand_name="DemoSusp",
            api_name="Sample API",
            therapeutic_class="Demo Class",
            pharmaceutical_category="Oral Suspension",
            strength="100 mg/5 mL",
            dosage_form="Oral suspension",
            route_of_administration="Oral",
            verification_status="demo",
            product_status="active",
        )
        session.add_all([patient, product])
        session.flush()

        rec_session = RecommendationSession(
            session_code="REC-001",
            patient_id=patient.id,
            requested_by=user.id,
            indication_input="Test indication",
            algorithm_version="1.0.0",
            weight_profile_version="DEV",
        )
        session.add(rec_session)
        session.flush()

        bad_result = RecommendationResult(
            session_id=rec_session.id,
            product_id=product.id,
            eligibility_status="EXCLUDED",
            rank_position=1,
            total_score=0.95,
            allergy_outcome="CONFIRMED_INGREDIENT_MATCH",
            interaction_summary_outcome="INTERACTION_DATA_INSUFFICIENT",
            contraindication_outcome="NONE",
            verification_status_snapshot="demo",
        )
        session.add(bad_result)
        with pytest.raises(IntegrityError):
            session.flush()


def test_drug_interaction_canonical_order_check(db_manager: DatabaseManager) -> None:
    with pytest.raises(IntegrityError):
        with db_manager.session() as session:
            session.add(
                DrugInteraction(
                    drug_a_normalized="warfarin",
                    drug_b_normalized="amoxicillin",  # Wrong alphabetical order.
                    severity_level="demo_test",
                    clinical_effect="Test check constraint",
                    evidence_source="Unit test synthetic record",
                    verification_status="demo",
                )
            )


def test_audit_logs_are_immutable(db_manager: DatabaseManager) -> None:
    event_id = str(uuid.uuid4())
    with db_manager.session() as session:
        session.add(
            AuditLog(
                event_uuid=event_id,
                action_type="UNIT_TEST",
                outcome="SUCCESS",
                summary_metadata_json="{}",
            )
        )

    with pytest.raises(IntegrityError):
        with db_manager.engine.begin() as conn:
            conn.execute(
                text("UPDATE audit_logs SET action_type = 'TAMPERED' WHERE event_uuid = :id"),
                {"id": event_id},
            )

    with pytest.raises(IntegrityError):
        with db_manager.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM audit_logs WHERE event_uuid = :id"),
                {"id": event_id},
            )


def test_clinical_reviews_are_immutable(db_manager: DatabaseManager) -> None:
    with db_manager.session() as session:
        user = _make_user("rev_user", "PHYSICIAN")
        session.add(user)
        session.flush()

        patient = Patient(
            patient_code="PAT-REV-1",
            display_name_enc="enc:v1:sample",
            created_by=user.id,
        )
        session.add(patient)
        session.flush()

        rec = RecommendationSession(
            session_code="REC-REV-1",
            patient_id=patient.id,
            requested_by=user.id,
            indication_input="Test",
            algorithm_version="1.0.0",
            weight_profile_version="DEV",
        )
        session.add(rec)
        session.flush()

        review = ClinicalReview(
            session_id=rec.id,
            reviewer_id=user.id,
            decision="Rejected by professional",
            rationale="Synthetic review immutability test.",
        )
        session.add(review)
        session.flush()
        review_id = review.id

    with pytest.raises(IntegrityError):
        with db_manager.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE clinical_reviews SET decision = 'Approved by professional' WHERE id = :id"
                ),
                {"id": review_id},
            )

    with pytest.raises(IntegrityError):
        with db_manager.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM clinical_reviews WHERE id = :id"),
                {"id": review_id},
            )
