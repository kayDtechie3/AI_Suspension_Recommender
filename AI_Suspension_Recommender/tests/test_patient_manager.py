"""Phase 3 tests for PatientManager: encryption, masking, duplicates, history, and RBAC."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from database.database_manager import DatabaseManager
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, AuthorizationError, SessionContext
from modules.patient_manager import DuplicatePatientError, PatientManager
from utils.security import FieldEncryptor
from utils.validators import (
    AllergenType,
    AllergyAssessmentStatus,
    PatientAllergySchema,
    PatientConditionSchema,
    PatientCreateSchema,
    PatientMedicationSchema,
    PatientUpdateSchema,
    UserCreateSchema,
    UserRole,
)


@pytest.fixture()
def patient_manager(
    db_manager: DatabaseManager,
    auth_service: AuthenticationService,
    audit_logger: AuditLogger,
    encryptor: FieldEncryptor,
) -> PatientManager:
    return PatientManager(db_manager, auth_service, audit_logger, encryptor)


@pytest.fixture()
def role_sessions(
    auth_service: AuthenticationService,
    seeded_admin_session: SessionContext,
) -> dict[str, SessionContext]:
    auth_service.create_user(
        UserCreateSchema(
            username="pharm_u",
            email="pharm@example.org",
            full_name="Pharm User",
            role=UserRole.PHARMACIST,
            password="Pharm!Password99",
        ),
        actor=seeded_admin_session,
    )
    auth_service.create_user(
        UserCreateSchema(
            username="tech_u",
            email="tech@example.org",
            full_name="Tech User",
            role=UserRole.TECHNICIAN,
            password="Tech!Password99",
        ),
        actor=seeded_admin_session,
    )
    auth_service.create_user(
        UserCreateSchema(
            username="audit_u",
            email="audit@example.org",
            full_name="Audit User",
            role=UserRole.AUDITOR,
            password="Audit!Password99",
        ),
        actor=seeded_admin_session,
    )
    return {
        "pharmacist": auth_service.authenticate("pharm_u", "Pharm!Password99"),
        "technician": auth_service.authenticate("tech_u", "Tech!Password99"),
        "auditor": auth_service.authenticate("audit_u", "Audit!Password99"),
    }


def test_register_encrypt_and_duplicate_prevention(
    patient_manager: PatientManager,
    role_sessions: dict[str, SessionContext],
    audit_logger: AuditLogger,
) -> None:
    pharm = role_sessions["pharmacist"]
    created = patient_manager.register_patient(
        PatientCreateSchema(
            patient_code="PAT-SYNTH-100",
            display_name_or_pseudonym="Synthetic Child Alpha",
            date_of_birth=date(2020, 5, 1),
            sex="Female",
            weight_kg=18.2,
            allergy_assessment_status=AllergyAssessmentStatus.UNKNOWN,
            clinical_notes="Private synthetic clinical note.",
            consent_recorded=True,
        ),
        actor=pharm,
    )
    assert created["patient_code"] == "PAT-SYNTH-100"

    # Exact patient_code duplicate rejected.
    with pytest.raises(DuplicatePatientError):
        patient_manager.register_patient(
            PatientCreateSchema(
                patient_code="PAT-SYNTH-100",
                display_name_or_pseudonym="Duplicate Code",
            ),
            actor=pharm,
        )

    # Soft duplicate warning on matching pseudonym + DOB.
    second = patient_manager.register_patient(
        PatientCreateSchema(
            patient_code="PAT-SYNTH-101",
            display_name_or_pseudonym="Synthetic Child Alpha",
            date_of_birth=date(2020, 5, 1),
        ),
        actor=pharm,
    )
    assert "PAT-SYNTH-100" in second["duplicate_warnings"]

    # Raw notes must never appear in audit logs.
    logs = audit_logger.list_recent(action_type="PATIENT_CREATE")
    assert all("Private synthetic clinical note" not in row.summary_metadata_json for row in logs)


def test_technician_sees_masked_patient_and_auditor_denied(
    patient_manager: PatientManager,
    role_sessions: dict[str, SessionContext],
) -> None:
    pharm = role_sessions["pharmacist"]
    tech = role_sessions["technician"]
    auditor = role_sessions["auditor"]

    created = patient_manager.register_patient(
        PatientCreateSchema(
            patient_code="PAT-MASK-1",
            display_name_or_pseudonym="Confidential Pseudonym",
            weight_kg=62.0,
        ),
        actor=pharm,
    )
    pid = created["patient_id"]

    full_profile = patient_manager.get_patient_profile(pid, pharm)
    assert full_profile.display_name == "Confidential Pseudonym"
    assert full_profile.is_masked is False

    masked_profile = patient_manager.get_patient_profile(pid, tech)
    assert masked_profile.display_name != "Confidential Pseudonym"
    assert masked_profile.is_masked is True

    with pytest.raises(AuthorizationError):
        patient_manager.search_patients(auditor)


def test_allergy_condition_medication_lifecycle(
    patient_manager: PatientManager,
    role_sessions: dict[str, SessionContext],
) -> None:
    pharm = role_sessions["pharmacist"]
    pid = patient_manager.register_patient(
        PatientCreateSchema(
            patient_code="PAT-CLIN-1",
            display_name_or_pseudonym="Synthetic Patient B",
            allergy_assessment_status=AllergyAssessmentStatus.UNKNOWN,
        ),
        actor=pharm,
    )["patient_id"]

    patient_manager.add_allergy(
        pid,
        PatientAllergySchema(
            allergen_name="Sodium Benzoate",
            allergen_type=AllergenType.EXCIPIENT,
            severity="moderate",
        ),
        actor=pharm,
    )
    # Cannot mark NONE_VERIFIED when active allergy exists.
    with pytest.raises(ValueError):
        patient_manager.mark_no_known_allergies_verified(pid, pharm)

    patient_manager.add_condition(
        pid, PatientConditionSchema(condition_name="Asthma", status="active"), actor=pharm
    )
    med = patient_manager.add_medication(
        pid,
        PatientMedicationSchema(generic_name="Warfarin", start_date=date(2025, 1, 1)),
        actor=pharm,
    )
    patient_manager.discontinue_medication(med.id, date(2026, 6, 1), pharm)
    changed = patient_manager.update_patient(
        pid, PatientUpdateSchema(weight_kg=71.5), pharm
    )
    assert changed == ["weight_kg"]

    profile = patient_manager.get_patient_profile(pid, pharm)
    assert profile.allergy_assessment_status == AllergyAssessmentStatus.DOCUMENTED.value
    assert len(profile.allergies) == 1
    assert len(profile.conditions) == 1
    assert profile.medications[0].is_active is False


def test_invalid_patient_weight_rejected() -> None:
    with pytest.raises(ValidationError):
        PatientCreateSchema(
            patient_code="PAT-BAD-WT",
            display_name_or_pseudonym="Bad Weight",
            weight_kg=-5.0,
        )
