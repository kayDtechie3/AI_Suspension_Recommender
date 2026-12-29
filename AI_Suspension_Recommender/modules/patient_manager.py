"""Patient management service with field-level encryption, RBAC, and audit trails."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from sqlalchemy import desc, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.database_manager import DatabaseManager
from database.models import (
    Patient,
    PatientAllergy,
    PatientCondition,
    PatientMedication,
    RecommendationSession,
)
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext, has_permission
from utils.helpers import compute_age_years
from utils.security import FieldEncryptor, mask_identifier, normalize_text
from utils.validators import (
    AllergyAssessmentStatus,
    AuditOutcome,
    PatientAllergySchema,
    PatientConditionSchema,
    PatientCreateSchema,
    PatientMedicationSchema,
    PatientUpdateSchema,
)


class DuplicatePatientError(ValueError):
    """Raised when registering a patient with an already existing patient_code."""


class PatientNotFoundError(LookupError):
    """Raised when a requested patient record does not exist."""


@dataclass
class PatientSummaryDTO:
    """Minimized patient row returned in search and list views."""

    id: int
    patient_code: str
    display_label: str
    age_years: Optional[float]
    sex: Optional[str]
    weight_kg: Optional[float]
    allergy_assessment_status: str
    consent_recorded: bool
    is_active: bool
    is_masked: bool


@dataclass
class PatientProfileDTO:
    """Full structured patient profile (fields decrypted only for authorized roles)."""

    id: int
    patient_code: str
    display_name: str
    date_of_birth: Optional[date]
    age_years: Optional[float]
    sex: Optional[str]
    weight_kg: Optional[float]
    allergy_assessment_status: str
    clinical_history: Optional[str]
    clinical_notes: Optional[str]
    consent_recorded: bool
    is_active: bool
    is_masked: bool
    allergies: List[PatientAllergy] = field(default_factory=list)
    conditions: List[PatientCondition] = field(default_factory=list)
    medications: List[PatientMedication] = field(default_factory=list)
    recommendation_sessions: List[Dict[str, object]] = field(default_factory=list)


class PatientManager:
    """Manages patient registration, search, clinical history, and allergy status."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        auth_service: AuthenticationService,
        audit_logger: AuditLogger,
        encryptor: FieldEncryptor,
    ) -> None:
        self._db = db_manager
        self._auth = auth_service
        self._audit = audit_logger
        self._encryptor = encryptor

    def _find_soft_duplicate_codes(
        self,
        db_session,
        display_name: str,
        dob: Optional[date],
    ) -> List[str]:
        """Detect potential duplicate patient records by normalized name + DOB."""
        if not dob:
            return []
        target_norm = normalize_text(display_name)
        matches: List[str] = []
        candidates = db_session.scalars(
            select(Patient).where(Patient.date_of_birth == dob, Patient.is_active.is_(True))
        ).all()
        for existing in candidates:
            existing_name = self._encryptor.decrypt(existing.display_name_enc) or ""
            if normalize_text(existing_name) == target_norm:
                matches.append(existing.patient_code)
        return matches

    def register_patient(
        self,
        payload: PatientCreateSchema,
        actor: SessionContext,
    ) -> Dict[str, object]:
        """Register a new patient record with encrypted sensitive fields."""
        active_actor = self._auth.require_permission(
            actor, "patient:create", entity_type="patients"
        )
        computed_age = payload.age_years
        if computed_age is None and payload.date_of_birth is not None:
            computed_age = compute_age_years(payload.date_of_birth)

        with self._db.session() as db_session:
            duplicate_warnings = self._find_soft_duplicate_codes(
                db_session, payload.display_name_or_pseudonym, payload.date_of_birth
            )
            patient = Patient(
                patient_code=payload.patient_code,
                display_name_enc=self._encryptor.encrypt(payload.display_name_or_pseudonym) or "",
                date_of_birth=payload.date_of_birth,
                age_years=computed_age,
                sex=payload.sex,
                weight_kg=payload.weight_kg,
                allergy_assessment_status=payload.allergy_assessment_status.value,
                clinical_history_enc=self._encryptor.encrypt(payload.clinical_history),
                clinical_notes_enc=self._encryptor.encrypt(payload.clinical_notes),
                consent_recorded=payload.consent_recorded,
                is_active=True,
                created_by=active_actor.user_id,
            )
            db_session.add(patient)
            try:
                db_session.flush()
            except IntegrityError as exc:
                raise DuplicatePatientError(
                    f"Patient code '{payload.patient_code}' already exists."
                ) from exc

            self._audit.log(
                action_type="PATIENT_CREATE",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patients",
                entity_id=patient.id,
                metadata={
                    "patient_code": patient.patient_code,
                    "allergy_assessment_status": patient.allergy_assessment_status,
                    "soft_duplicate_count": len(duplicate_warnings),
                },
                session=db_session,
            )
            return {
                "patient_id": patient.id,
                "patient_code": patient.patient_code,
                "duplicate_warnings": duplicate_warnings,
            }

    def search_patients(
        self,
        actor: SessionContext,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
    ) -> List[PatientSummaryDTO]:
        """Search patients by patient_code or display pseudonym (masked for technicians)."""
        can_full_read = has_permission(actor.role, "patient:read")
        required_perm = "patient:read" if can_full_read else "patient:read_masked"
        active_actor = self._auth.require_permission(
            actor, required_perm, entity_type="patients"
        )
        capped_limit = max(1, min(limit, 200))
        norm_query = normalize_text(query)

        with self._db.session() as db_session:
            stmt = select(Patient)
            if not include_inactive:
                stmt = stmt.where(Patient.is_active.is_(True))
            stmt = stmt.order_by(desc(Patient.created_at), desc(Patient.id)).limit(capped_limit * 2)
            rows = list(db_session.scalars(stmt).all())

            results: List[PatientSummaryDTO] = []
            for row in rows:
                decrypted_name = self._encryptor.decrypt(row.display_name_enc) or ""
                if norm_query:
                    matches_code = norm_query in normalize_text(row.patient_code)
                    matches_name = can_full_read and (norm_query in normalize_text(decrypted_name))
                    if not (matches_code or matches_name):
                        continue
                results.append(
                    PatientSummaryDTO(
                        id=row.id,
                        patient_code=row.patient_code,
                        display_label=(
                            decrypted_name if can_full_read else mask_identifier(decrypted_name)
                        ),
                        age_years=row.age_years,
                        sex=row.sex,
                        weight_kg=row.weight_kg,
                        allergy_assessment_status=row.allergy_assessment_status,
                        consent_recorded=row.consent_recorded,
                        is_active=row.is_active,
                        is_masked=not can_full_read,
                    )
                )
                if len(results) >= capped_limit:
                    break

            self._audit.log(
                action_type="PATIENT_SEARCH",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patients",
                metadata={"result_count": len(results), "masked": not can_full_read},
                session=db_session,
            )
            return results

    def get_patient_profile(
        self,
        patient_id: int,
        actor: SessionContext,
    ) -> PatientProfileDTO:
        """Load complete patient profile with allergies, conditions, meds, and session history."""
        can_full_read = has_permission(actor.role, "patient:read")
        required_perm = "patient:read" if can_full_read else "patient:read_masked"
        active_actor = self._auth.require_permission(
            actor, required_perm, entity_type="patients", entity_id=patient_id
        )

        with self._db.session() as db_session:
            stmt = (
                select(Patient)
                .options(
                    selectinload(Patient.allergies),
                    selectinload(Patient.conditions),
                    selectinload(Patient.medications),
                )
                .where(Patient.id == patient_id)
            )
            patient = db_session.scalar(stmt)
            if patient is None:
                raise PatientNotFoundError(f"Patient ID {patient_id} was not found.")

            decrypted_name = self._encryptor.decrypt(patient.display_name_enc) or ""
            decrypted_history = (
                self._encryptor.decrypt(patient.clinical_history_enc)
                if can_full_read
                else None
            )
            decrypted_notes = (
                self._encryptor.decrypt(patient.clinical_notes_enc)
                if can_full_read
                else None
            )

            sessions = db_session.scalars(
                select(RecommendationSession)
                .where(RecommendationSession.patient_id == patient.id)
                .order_by(desc(RecommendationSession.created_at))
                .limit(50)
            ).all()
            session_summaries = [
                {
                    "id": s.id,
                    "session_code": s.session_code,
                    "indication_input": s.indication_input,
                    "overall_status": s.overall_status,
                    "has_safety_alerts": s.has_safety_alerts,
                    "has_demo_data": s.has_demo_data,
                    "created_at": s.created_at,
                }
                for s in sessions
            ]

            self._audit.log(
                action_type="PATIENT_VIEW",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patients",
                entity_id=patient.id,
                metadata={"patient_code": patient.patient_code, "masked": not can_full_read},
                session=db_session,
            )

            return PatientProfileDTO(
                id=patient.id,
                patient_code=patient.patient_code,
                display_name=(
                    decrypted_name if can_full_read else mask_identifier(decrypted_name)
                ),
                date_of_birth=patient.date_of_birth,
                age_years=patient.age_years,
                sex=patient.sex,
                weight_kg=patient.weight_kg,
                allergy_assessment_status=patient.allergy_assessment_status,
                clinical_history=decrypted_history,
                clinical_notes=decrypted_notes,
                consent_recorded=patient.consent_recorded,
                is_active=patient.is_active,
                is_masked=not can_full_read,
                allergies=list(patient.allergies),
                conditions=list(patient.conditions),
                medications=list(patient.medications),
                recommendation_sessions=session_summaries,
            )

    def update_patient(
        self,
        patient_id: int,
        payload: PatientUpdateSchema,
        actor: SessionContext,
    ) -> List[str]:
        """Update allowed patient fields and audit changed field names (no raw PHI)."""
        active_actor = self._auth.require_permission(
            actor, "patient:update", entity_type="patients", entity_id=patient_id
        )
        updates = payload.model_dump(exclude_unset=True)
        changed_fields: List[str] = []

        with self._db.session() as db_session:
            patient = db_session.get(Patient, patient_id)
            if patient is None:
                raise PatientNotFoundError(f"Patient ID {patient_id} was not found.")

            if "display_name_or_pseudonym" in updates and updates["display_name_or_pseudonym"]:
                patient.display_name_enc = (
                    self._encryptor.encrypt(updates["display_name_or_pseudonym"]) or ""
                )
                changed_fields.append("display_name")
            if "date_of_birth" in updates:
                patient.date_of_birth = updates["date_of_birth"]
                if "age_years" not in updates and updates["date_of_birth"] is not None:
                    patient.age_years = compute_age_years(updates["date_of_birth"])
                changed_fields.append("date_of_birth")
            if "age_years" in updates:
                patient.age_years = updates["age_years"]
                changed_fields.append("age_years")
            if "sex" in updates:
                patient.sex = updates["sex"]
                changed_fields.append("sex")
            if "weight_kg" in updates:
                patient.weight_kg = updates["weight_kg"]
                changed_fields.append("weight_kg")
            if "allergy_assessment_status" in updates and updates["allergy_assessment_status"]:
                new_status = updates["allergy_assessment_status"]
                patient.allergy_assessment_status = (
                    new_status.value
                    if isinstance(new_status, AllergyAssessmentStatus)
                    else str(new_status)
                )
                changed_fields.append("allergy_assessment_status")
            if "clinical_history" in updates:
                patient.clinical_history_enc = self._encryptor.encrypt(
                    updates["clinical_history"]
                )
                changed_fields.append("clinical_history")
            if "clinical_notes" in updates:
                patient.clinical_notes_enc = self._encryptor.encrypt(
                    updates["clinical_notes"]
                )
                changed_fields.append("clinical_notes")
            if "consent_recorded" in updates and updates["consent_recorded"] is not None:
                patient.consent_recorded = bool(updates["consent_recorded"])
                changed_fields.append("consent_recorded")

            self._audit.log(
                action_type="PATIENT_UPDATE",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patients",
                entity_id=patient.id,
                metadata={
                    "patient_code": patient.patient_code,
                    "changed_fields": sorted(changed_fields),
                },
                session=db_session,
            )
            return changed_fields

    def add_allergy(
        self,
        patient_id: int,
        payload: PatientAllergySchema,
        actor: SessionContext,
    ) -> PatientAllergy:
        """Record a documented patient allergy and set status to DOCUMENTED."""
        can_write = has_permission(actor.role, "patient:clinical_write")
        perm = "patient:clinical_write" if can_write else "patient:clinical_draft"
        active_actor = self._auth.require_permission(
            actor, perm, entity_type="patient_allergies", entity_id=patient_id
        )
        norm = normalize_text(payload.allergen_name)
        with self._db.session() as db_session:
            patient = db_session.get(Patient, patient_id)
            if patient is None:
                raise PatientNotFoundError(f"Patient ID {patient_id} was not found.")
            allergy = PatientAllergy(
                patient_id=patient.id,
                allergen_name=payload.allergen_name,
                normalized_allergen=norm,
                allergen_type=payload.allergen_type.value,
                reaction_description=payload.reaction_description,
                severity=payload.severity,
                verification_status=(
                    payload.verification_status.value if can_write else "unverified"
                ),
                is_active=True,
            )
            patient.allergy_assessment_status = AllergyAssessmentStatus.DOCUMENTED.value
            db_session.add(allergy)
            db_session.flush()
            self._audit.log(
                action_type="PATIENT_ALLERGY_ADD",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patient_allergies",
                entity_id=allergy.id,
                metadata={
                    "patient_id": patient.id,
                    "allergen_type": allergy.allergen_type,
                    "verification_status": allergy.verification_status,
                },
                session=db_session,
            )
            return allergy

    def mark_no_known_allergies_verified(
        self,
        patient_id: int,
        actor: SessionContext,
    ) -> None:
        """Explicitly record verified absence of documented allergies (clinical role only)."""
        active_actor = self._auth.require_permission(
            actor, "patient:clinical_write", entity_type="patients", entity_id=patient_id
        )
        with self._db.session() as db_session:
            patient = db_session.get(Patient, patient_id)
            if patient is None:
                raise PatientNotFoundError(f"Patient ID {patient_id} was not found.")
            active_allergies = db_session.scalars(
                select(PatientAllergy).where(
                    PatientAllergy.patient_id == patient.id,
                    PatientAllergy.is_active.is_(True),
                )
            ).all()
            if active_allergies:
                raise ValueError(
                    "Cannot mark NONE_VERIFIED while active allergies are documented."
                )
            patient.allergy_assessment_status = AllergyAssessmentStatus.NONE_VERIFIED.value
            self._audit.log(
                action_type="PATIENT_ALLERGY_STATUS_VERIFIED_NONE",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patients",
                entity_id=patient.id,
                session=db_session,
            )

    def add_condition(
        self,
        patient_id: int,
        payload: PatientConditionSchema,
        actor: SessionContext,
    ) -> PatientCondition:
        """Add a relevant medical condition to the patient's profile."""
        perm = (
            "patient:clinical_write"
            if has_permission(actor.role, "patient:clinical_write")
            else "patient:clinical_draft"
        )
        active_actor = self._auth.require_permission(
            actor, perm, entity_type="patient_conditions", entity_id=patient_id
        )
        with self._db.session() as db_session:
            patient = db_session.get(Patient, patient_id)
            if patient is None:
                raise PatientNotFoundError(f"Patient ID {patient_id} was not found.")
            condition = PatientCondition(
                patient_id=patient.id,
                condition_name=payload.condition_name,
                normalized_condition=normalize_text(payload.condition_name),
                code_system=payload.code_system,
                condition_code=payload.condition_code,
                status=payload.status,
                notes=payload.notes,
            )
            db_session.add(condition)
            db_session.flush()
            self._audit.log(
                action_type="PATIENT_CONDITION_ADD",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patient_conditions",
                entity_id=condition.id,
                metadata={"patient_id": patient.id, "status": condition.status},
                session=db_session,
            )
            return condition

    def add_medication(
        self,
        patient_id: int,
        payload: PatientMedicationSchema,
        actor: SessionContext,
    ) -> PatientMedication:
        """Add a current or historical medication entry for the patient."""
        perm = (
            "patient:clinical_write"
            if has_permission(actor.role, "patient:clinical_write")
            else "patient:clinical_draft"
        )
        active_actor = self._auth.require_permission(
            actor, perm, entity_type="patient_medications", entity_id=patient_id
        )
        with self._db.session() as db_session:
            patient = db_session.get(Patient, patient_id)
            if patient is None:
                raise PatientNotFoundError(f"Patient ID {patient_id} was not found.")
            med = PatientMedication(
                patient_id=patient.id,
                generic_name=payload.generic_name,
                normalized_generic=normalize_text(payload.generic_name),
                brand_name=payload.brand_name,
                dosage_form=payload.dosage_form,
                start_date=payload.start_date,
                end_date=payload.end_date,
                is_active=payload.is_active,
            )
            db_session.add(med)
            db_session.flush()
            self._audit.log(
                action_type="PATIENT_MEDICATION_ADD",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patient_medications",
                entity_id=med.id,
                metadata={"patient_id": patient.id, "is_active": med.is_active},
                session=db_session,
            )
            return med

    def discontinue_medication(
        self,
        medication_id: int,
        end_date: Optional[date],
        actor: SessionContext,
    ) -> None:
        """Mark a patient medication inactive while preserving medication history."""
        active_actor = self._auth.require_permission(
            actor, "patient:clinical_write", entity_type="patient_medications", entity_id=medication_id
        )
        with self._db.session() as db_session:
            med = db_session.get(PatientMedication, medication_id)
            if med is None:
                raise LookupError(f"Medication ID {medication_id} not found.")
            med.is_active = False
            med.end_date = end_date or date.today()
            self._audit.log(
                action_type="PATIENT_MEDICATION_DISCONTINUE",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="patient_medications",
                entity_id=med.id,
                metadata={"patient_id": med.patient_id},
                session=db_session,
            )

    def get_active_allergies(self, patient_id: int) -> List[PatientAllergy]:
        """Internal domain helper for safety screening modules."""
        with self._db.session() as db_session:
            return list(
                db_session.scalars(
                    select(PatientAllergy).where(
                        PatientAllergy.patient_id == patient_id,
                        PatientAllergy.is_active.is_(True),
                    )
                ).all()
            )

    def get_active_conditions(self, patient_id: int) -> List[PatientCondition]:
        """Internal domain helper for contraindication screening modules."""
        with self._db.session() as db_session:
            return list(
                db_session.scalars(
                    select(PatientCondition).where(
                        PatientCondition.patient_id == patient_id,
                        PatientCondition.status == "active",
                    )
                ).all()
            )

    def get_active_medications(self, patient_id: int) -> List[PatientMedication]:
        """Internal domain helper for drug interaction screening modules."""
        with self._db.session() as db_session:
            return list(
                db_session.scalars(
                    select(PatientMedication).where(
                        PatientMedication.patient_id == patient_id,
                        PatientMedication.is_active.is_(True),
                    )
                ).all()
            )
