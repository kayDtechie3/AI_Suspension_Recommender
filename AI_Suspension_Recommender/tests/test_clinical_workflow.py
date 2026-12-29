"""Phase 5 UAT integration suite covering all 10 required clinical scenarios."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from config.settings import Settings
from database.database_manager import DatabaseManager
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, AuthorizationError, SessionContext
from modules.clinical_workflow import ClinicalWorkflow, WorkflowError
from modules.contraindication_checker import ContraindicationChecker
from modules.explanation_engine import ExplanationEngine
from modules.interaction_checker import InteractionChecker
from modules.patient_manager import PatientManager
from modules.pharmaceutical_manager import PharmaceuticalManager
from modules.recommendation_engine import (
    MissingClinicalInfoError,
    RecommendationEngine,
    RecommendationRequest,
)
from modules.safety_checker import SafetyChecker
from utils.security import FieldEncryptor
from utils.validators import (
    AllergenType,
    AllergyAssessmentStatus,
    AllergyOutcome,
    InteractionOutcome,
    PatientAllergySchema,
    PatientConditionSchema,
    PatientCreateSchema,
    PatientMedicationSchema,
    ReviewDecision,
    UserCreateSchema,
    UserRole,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture()
def uat_env(
    db_manager: DatabaseManager,
    test_settings: Settings,
    auth_service: AuthenticationService,
    audit_logger: AuditLogger,
    encryptor: FieldEncryptor,
    seeded_admin_session: SessionContext,
):
    auth_service.create_user(
        UserCreateSchema(
            username="uat_pharm",
            email="uat_p@example.org",
            full_name="UAT Pharmacist",
            role=UserRole.PHARMACIST,
            password="Uat!Password99",
        ),
        actor=seeded_admin_session,
    )
    auth_service.create_user(
        UserCreateSchema(
            username="uat_tech",
            email="uat_t@example.org",
            full_name="UAT Technician",
            role=UserRole.TECHNICIAN,
            password="Uat!Password99",
        ),
        actor=seeded_admin_session,
    )
    pharm = auth_service.authenticate("uat_pharm", "Uat!Password99")
    tech = auth_service.authenticate("uat_tech", "Uat!Password99")

    patient_mgr = PatientManager(db_manager, auth_service, audit_logger, encryptor)
    pharm_mgr = PharmaceuticalManager(db_manager, auth_service, audit_logger)
    pharm_mgr.import_products_from_csv(
        (DATA_DIR / "formulary_template.csv").read_text(encoding="utf-8"), pharm
    )
    pharm_mgr.import_interactions_from_csv(
        (DATA_DIR / "interaction_template.csv").read_text(encoding="utf-8"), pharm
    )

    safety = SafetyChecker(
        db_manager, auth_service, audit_logger, DATA_DIR / "allergen_synonyms.json"
    )
    inter = InteractionChecker(db_manager, auth_service, audit_logger)
    ci = ContraindicationChecker()
    explainer = ExplanationEngine()
    engine = RecommendationEngine(test_settings, safety, ci, inter, explainer)
    workflow = ClinicalWorkflow(
        db_manager, auth_service, audit_logger, engine, safety, inter
    )
    return patient_mgr, workflow, audit_logger, pharm, tech


def test_uat_scenario_1_no_documented_allergies(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-01",
            display_name_or_pseudonym="Synth Alpha",
            weight_kg=18.5,
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm,
    )["patient_id"]

    _, _, out = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="fever"), pharm
    )
    complete_item = next(c for c in out.ranked_candidates if c.product_code == "DEMO-SUSP-002")
    assert complete_item.allergy_report.overall_outcome == AllergyOutcome.NO_DOCUMENTED_MATCH
    assert not out.excluded_candidates


def test_uat_scenario_2_matching_ingredient_allergy(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-02",
            display_name_or_pseudonym="Synth Beta",
            allergy_assessment_status=AllergyAssessmentStatus.DOCUMENTED,
        ),
        actor=pharm,
    )["patient_id"]
    patient_mgr.add_allergy(
        pid,
        PatientAllergySchema(allergen_name="sodium benzoate", allergen_type=AllergenType.EXCIPIENT),
        actor=pharm,
    )

    _, _, out = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="susceptible bacterial infection"), pharm
    )
    assert any(c.product_code == "DEMO-SUSP-004" for c in out.excluded_candidates)
    assert all(c.product_code != "DEMO-SUSP-004" for c in out.ranked_candidates)


def test_uat_scenario_3_multiple_current_medications(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-03",
            display_name_or_pseudonym="Synth Gamma",
            weight_kg=78.0,
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm,
    )["patient_id"]
    for med in ("warfarin", "lisinopril", "atorvastatin"):
        patient_mgr.add_medication(
            pid, PatientMedicationSchema(generic_name=med, start_date=date(2025, 1, 1)), pharm
        )

    _, _, out = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="inflammation"), pharm
    )
    ibu_demo = next(c for c in out.ranked_candidates if c.product_code == "DEMO-SUSP-003")
    assert ibu_demo.interaction_report.has_interaction is True
    assert ibu_demo.interaction_report.has_high_severity_interaction is True
    assert ibu_demo.interaction_report.has_data_gaps is True  # atorvastatin pair not in DB


def test_uat_scenario_4_relevant_contraindication(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-04",
            display_name_or_pseudonym="Synth Delta",
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm,
    )["patient_id"]
    patient_mgr.add_condition(
        pid, PatientConditionSchema(condition_name="Active peptic ulcer"), pharm
    )

    _, _, out = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="fever"), pharm
    )
    assert any(c.product_code == "DEMO-SUSP-003" for c in out.excluded_candidates)


def test_uat_scenario_5_missing_clinical_information(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-05",
            display_name_or_pseudonym="Synth Epsilon",
            allergy_assessment_status=AllergyAssessmentStatus.UNKNOWN,
        ),
        actor=pharm,
    )["patient_id"]

    with pytest.raises(MissingClinicalInfoError):
        workflow.run_recommendation_session(
            RecommendationRequest(
                patient_id=pid,
                indication="fever",
                require_known_allergy_status=True,
            ),
            pharm,
        )


def test_uat_scenario_6_no_eligible_product(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-06",
            display_name_or_pseudonym="Synth Rare",
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm,
    )["patient_id"]

    _, _, out = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="nonexistent condition xyz"), pharm
    )
    assert out.ranked_candidates == []
    assert out.excluded_candidates == []
    assert any("No active pharmaceutical suspension matched" in w for w in out.global_warnings)


def test_uat_scenario_7_multiple_eligible_products_ranked(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-07",
            display_name_or_pseudonym="Synth Multi",
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm,
    )["patient_id"]

    _, _, out = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="fever"), pharm
    )
    assert len(out.ranked_candidates) >= 3
    positions = [c.rank_position for c in out.ranked_candidates]
    assert positions == list(range(1, len(out.ranked_candidates) + 1))


def test_uat_scenario_8_incomplete_interaction_database(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-08",
            display_name_or_pseudonym="Synth Gap",
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm,
    )["patient_id"]
    patient_mgr.add_medication(
        pid, PatientMedicationSchema(generic_name="unlisted-drug-alpha"), pharm
    )

    _, _, out = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="fever"), pharm
    )
    assert out.ranked_candidates[0].interaction_report.summary_outcome == (
        InteractionOutcome.INTERACTION_DATA_INSUFFICIENT
    )


def test_uat_scenario_9_unauthorized_approval_denied_and_audited(uat_env) -> None:
    patient_mgr, workflow, audit_logger, pharm, tech = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-09",
            display_name_or_pseudonym="Synth RBAC",
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm,
    )["patient_id"]
    session_id, _, _ = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="fever"), pharm
    )

    with pytest.raises(AuthorizationError):
        workflow.submit_clinical_review(
            session_id=session_id,
            decision=ReviewDecision.APPROVED,
            rationale="Attempted approval by unauthorized technician.",
            actor=tech,
        )

    denied = audit_logger.list_recent(action_type="UNAUTHORIZED_ACCESS_ATTEMPT", outcome="DENIED")
    assert any(ev.actor_user_id == tech.user_id for ev in denied)


def test_uat_scenario_10_professional_reviews_and_rejects(uat_env) -> None:
    patient_mgr, workflow, _, pharm, _ = uat_env
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="UAT-10",
            display_name_or_pseudonym="Synth Reject",
            allergy_assessment_status=AllergyAssessmentStatus.DOCUMENTED,
        ),
        actor=pharm,
    )["patient_id"]
    patient_mgr.add_allergy(
        pid, PatientAllergySchema(allergen_name="sodium benzoate", allergen_type=AllergenType.EXCIPIENT), pharm
    )
    session_id, _, out = workflow.run_recommendation_session(
        RecommendationRequest(patient_id=pid, indication="fever"), pharm
    )

    # Selecting an excluded product must fail hard.
    excluded_pid = out.excluded_candidates[0].product_id
    with pytest.raises(WorkflowError, match="Safety-excluded"):
        workflow.submit_clinical_review(
            session_id=session_id,
            decision=ReviewDecision.APPROVED,
            rationale="Trying to approve an excluded option must fail.",
            actor=pharm,
            selected_product_id=excluded_pid,
        )

    # Professional rejects with documented rationale -> terminal status locked.
    review = workflow.submit_clinical_review(
        session_id=session_id,
        decision=ReviewDecision.REJECTED,
        rationale="Demo-only data present; deferring to verified institutional formulary.",
        actor=pharm,
    )
    assert review.decision == ReviewDecision.REJECTED.value

    detail = workflow.get_session_detail(session_id, pharm)
    assert detail.session.overall_status == ReviewDecision.REJECTED.value
    assert len(detail.reviews) == 1

    with pytest.raises(WorkflowError, match="already finalized"):
        workflow.submit_clinical_review(
            session_id=session_id,
            decision=ReviewDecision.APPROVED,
            rationale="Cannot overwrite finalized rejection.",
            actor=pharm,
        )
