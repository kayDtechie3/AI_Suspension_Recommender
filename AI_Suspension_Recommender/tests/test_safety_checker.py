"""Phase 4 tests for the 4-state Allergy Detection and Safety Checker."""

from __future__ import annotations

from pathlib import Path

import pytest

from database.database_manager import DatabaseManager
from database.models import AllergyScreeningResult
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, AuthorizationError, SessionContext
from modules.patient_manager import PatientManager
from modules.pharmaceutical_manager import PharmaceuticalManager
from modules.safety_checker import SafetyChecker, worst_allergy_outcome
from sqlalchemy import select
from utils.security import FieldEncryptor
from utils.validators import (
    AllergenType,
    AllergyAssessmentStatus,
    AllergyOutcome,
    PatientAllergySchema,
    PatientCreateSchema,
    UserCreateSchema,
    UserRole,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture()
def safety_bundle(
    db_manager: DatabaseManager,
    auth_service: AuthenticationService,
    audit_logger: AuditLogger,
    encryptor: FieldEncryptor,
    seeded_admin_session: SessionContext,
):
    auth_service.create_user(
        UserCreateSchema(
            username="safety_pharm",
            email="sp@example.org",
            full_name="Safety Pharmacist",
            role=UserRole.PHARMACIST,
            password="Safe!Password99",
        ),
        actor=seeded_admin_session,
    )
    auth_service.create_user(
        UserCreateSchema(
            username="safety_auditor",
            email="sa@example.org",
            full_name="Safety Auditor",
            role=UserRole.AUDITOR,
            password="Safe!Password99",
        ),
        actor=seeded_admin_session,
    )
    pharm_ctx = auth_service.authenticate("safety_pharm", "Safe!Password99")
    auditor_ctx = auth_service.authenticate("safety_auditor", "Safe!Password99")

    patient_mgr = PatientManager(db_manager, auth_service, audit_logger, encryptor)
    pharm_mgr = PharmaceuticalManager(db_manager, auth_service, audit_logger)
    checker = SafetyChecker(
        db_manager,
        auth_service,
        audit_logger,
        synonyms_path=DATA_DIR / "allergen_synonyms.json",
    )

    csv_text = (DATA_DIR / "formulary_template.csv").read_text(encoding="utf-8")
    pharm_mgr.import_products_from_csv(csv_text, pharm_ctx)
    products = {p.product_code: p for p in pharm_mgr.search_products(limit=50)}
    return db_manager, patient_mgr, checker, products, pharm_ctx, auditor_ctx


def test_precedence_ordering() -> None:
    assert (
        worst_allergy_outcome(
            [
                AllergyOutcome.NO_DOCUMENTED_MATCH,
                AllergyOutcome.INFORMATION_UNAVAILABLE,
                AllergyOutcome.POTENTIAL_INGREDIENT_MATCH,
                AllergyOutcome.CONFIRMED_INGREDIENT_MATCH,
            ]
        )
        == AllergyOutcome.CONFIRMED_INGREDIENT_MATCH
    )
    assert worst_allergy_outcome([]) == AllergyOutcome.INFORMATION_UNAVAILABLE


def test_exact_excipient_and_synonym_allergy_matches(safety_bundle) -> None:
    db_manager, patient_mgr, checker, products, pharm_ctx, _ = safety_bundle

    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="PAT-ALG-1",
            display_name_or_pseudonym="Synth Allergy Case",
            allergy_assessment_status=AllergyAssessmentStatus.DOCUMENTED,
        ),
        actor=pharm_ctx,
    )["patient_id"]
    patient_mgr.add_allergy(
        pid,
        PatientAllergySchema(allergen_name="penicillin", allergen_type=AllergenType.API),
        actor=pharm_ctx,
    )
    patient_mgr.add_allergy(
        pid,
        PatientAllergySchema(allergen_name="sodium benzoate", allergen_type=AllergenType.EXCIPIENT),
        actor=pharm_ctx,
    )

    # DEMO-SUSP-004 contains Amoxicillin (synonym/class of penicillin) and sodium benzoate (exact excipient).
    report = checker.screen_patient_product(pid, products["DEMO-SUSP-004"].id, pharm_ctx)
    assert report.overall_outcome == AllergyOutcome.CONFIRMED_INGREDIENT_MATCH
    assert report.is_hard_exclusion is True

    # Confirm persisted in DB.
    with db_manager.session() as session:
        rows = session.scalars(select(AllergyScreeningResult)).all()
        assert len(rows) >= 1


def test_unknown_allergy_or_incomplete_excipients_return_information_unavailable(
    safety_bundle,
) -> None:
    _, patient_mgr, checker, products, pharm_ctx, _ = safety_bundle

    # Case A: UNKNOWN allergy status against complete product -> INFORMATION_UNAVAILABLE.
    pid_unknown = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="PAT-ALG-UNK",
            display_name_or_pseudonym="Synth Unknown Allergy",
            allergy_assessment_status=AllergyAssessmentStatus.UNKNOWN,
        ),
        actor=pharm_ctx,
    )["patient_id"]
    rep_unk = checker.screen_patient_product(pid_unknown, products["DEMO-SUSP-002"].id, pharm_ctx)
    assert rep_unk.overall_outcome == AllergyOutcome.INFORMATION_UNAVAILABLE

    # Case B: NONE_VERIFIED against incomplete-excipient product DEMO-SUSP-005 -> INFORMATION_UNAVAILABLE.
    pid_none = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="PAT-ALG-NONE",
            display_name_or_pseudonym="Synth Verified None",
            allergy_assessment_status=AllergyAssessmentStatus.NONE_VERIFIED,
        ),
        actor=pharm_ctx,
    )["patient_id"]
    rep_inc = checker.screen_patient_product(pid_none, products["DEMO-SUSP-005"].id, pharm_ctx)
    assert rep_inc.overall_outcome == AllergyOutcome.INFORMATION_UNAVAILABLE

    # Case C: NONE_VERIFIED against complete product DEMO-SUSP-002 -> NO_DOCUMENTED_MATCH.
    rep_ok = checker.screen_patient_product(pid_none, products["DEMO-SUSP-002"].id, pharm_ctx)
    assert rep_ok.overall_outcome == AllergyOutcome.NO_DOCUMENTED_MATCH


def test_auditor_cannot_execute_safety_check(safety_bundle) -> None:
    _, patient_mgr, checker, products, pharm_ctx, auditor_ctx = safety_bundle
    pid = patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="PAT-ALG-RBAC",
            display_name_or_pseudonym="RBAC Case",
        ),
        actor=pharm_ctx,
    )["patient_id"]
    with pytest.raises(AuthorizationError):
        checker.screen_patient_product(pid, products["DEMO-SUSP-001"].id, auditor_ctx)
