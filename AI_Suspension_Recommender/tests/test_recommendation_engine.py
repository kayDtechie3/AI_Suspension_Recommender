"""Phase 5 tests for RecommendationEngine invariants and pluggable rankers."""

from __future__ import annotations

from pathlib import Path

import pytest

from config.settings import Settings
from database.database_manager import DatabaseManager
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext
from modules.contraindication_checker import ContraindicationChecker
from modules.explanation_engine import ExplanationEngine
from modules.interaction_checker import InteractionChecker
from modules.patient_manager import PatientManager
from modules.pharmaceutical_manager import PharmaceuticalManager
from modules.recommendation_engine import (
    DeterministicWeightedRanker,
    FormulationConstraints,
    MissingClinicalInfoError,
    RecommendationEngine,
    RecommendationRequest,
    TFIDFCosineSimilarityRanker,
)
from modules.safety_checker import SafetyChecker
from utils.security import FieldEncryptor
from utils.validators import (
    AllergenType,
    AllergyAssessmentStatus,
    EligibilityStatus,
    PatientAllergySchema,
    PatientCreateSchema,
    UserCreateSchema,
    UserRole,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture()
def engine_env(
    db_manager: DatabaseManager,
    test_settings: Settings,
    auth_service: AuthenticationService,
    audit_logger: AuditLogger,
    encryptor: FieldEncryptor,
    seeded_admin_session: SessionContext,
):
    auth_service.create_user(
        UserCreateSchema(
            username="eng_pharm",
            email="eng@example.org",
            full_name="Engine Pharmacist",
            role=UserRole.PHARMACIST,
            password="Eng!Password99",
        ),
        actor=seeded_admin_session,
    )
    pharm_ctx = auth_service.authenticate("eng_pharm", "Eng!Password99")

    patient_mgr = PatientManager(db_manager, auth_service, audit_logger, encryptor)
    pharm_mgr = PharmaceuticalManager(db_manager, auth_service, audit_logger)
    pharm_mgr.import_products_from_csv(
        (DATA_DIR / "formulary_template.csv").read_text(encoding="utf-8"), pharm_ctx
    )
    pharm_mgr.import_interactions_from_csv(
        (DATA_DIR / "interaction_template.csv").read_text(encoding="utf-8"), pharm_ctx
    )

    safety = SafetyChecker(
        db_manager, auth_service, audit_logger, DATA_DIR / "allergen_synonyms.json"
    )
    inter = InteractionChecker(db_manager, auth_service, audit_logger)
    ci = ContraindicationChecker()
    explainer = ExplanationEngine()
    engine = RecommendationEngine(test_settings, safety, ci, inter, explainer)
    return db_manager, test_settings, patient_mgr, engine, safety, ci, inter, explainer, pharm_ctx


def test_hard_safety_gate_cannot_be_overridden_by_score(engine_env) -> None:
    db_manager, _, patient_mgr, engine, *_rest, pharm_ctx = engine_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="PAT-GATE-1",
            display_name_or_pseudonym="Gate Case",
            allergy_assessment_status=AllergyAssessmentStatus.DOCUMENTED,
        ),
        actor=pharm_ctx,
    )["patient_id"]
    patient_mgr.add_allergy(
        pid,
        PatientAllergySchema(allergen_name="sodium benzoate", allergen_type=AllergenType.EXCIPIENT),
        actor=pharm_ctx,
    )

    with db_manager.session() as session:
        out = engine.run(
            RecommendationRequest(patient_id=pid, indication="fever"),
            db_session=session,
        )

    excluded_codes = {e.product_code for e in out.excluded_candidates}
    ranked_codes = {e.product_code for e in out.ranked_candidates}
    assert "DEMO-SUSP-001" in excluded_codes
    assert "DEMO-SUSP-001" not in ranked_codes
    for ex in out.excluded_candidates:
        assert ex.rank_position is None
        assert ex.total_score is None
        assert ex.eligibility_status == EligibilityStatus.EXCLUDED
        assert ex.explanation.summary_text.startswith("EXCLUDED")

    # Sugar-free DEMO-SUSP-002 (no benzoate) remains ranked!
    assert "DEMO-SUSP-002" in ranked_codes


def test_missing_indication_halts_workflow(engine_env) -> None:
    db_manager, _, patient_mgr, engine, *_rest, pharm_ctx = engine_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="PAT-MISS-1",
            display_name_or_pseudonym="Missing Case",
        ),
        actor=pharm_ctx,
    )["patient_id"]

    with pytest.raises(MissingClinicalInfoError):
        with db_manager.session() as session:
            engine.run(
                RecommendationRequest(patient_id=pid, indication=""),
                db_session=session,
            )


def test_tfidf_ranker_plugin_preserves_safety_gate(engine_env) -> None:
    db_manager, settings, patient_mgr, _, safety, ci, inter, explainer, pharm_ctx = engine_env
    hybrid_ranker = TFIDFCosineSimilarityRanker(
        DeterministicWeightedRanker(settings.ranking_weights, clinically_validated=False),
        blend=0.2,
    )
    hybrid_engine = RecommendationEngine(
        settings, safety, ci, inter, explainer, ranker=hybrid_ranker
    )
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="PAT-TFIDF-1",
            display_name_or_pseudonym="TFIDF Case",
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm_ctx,
    )["patient_id"]

    with db_manager.session() as session:
        out = hybrid_engine.run(
            RecommendationRequest(
                patient_id=pid,
                indication="fever",
                formulation_constraints=FormulationConstraints(route_of_administration="Oral"),
            ),
            db_session=session,
        )
    assert len(out.ranked_candidates) >= 2
    assert out.ranked_candidates[0].score_breakdown["strategy"] == "hybrid_tfidf_cosine_experimental"
