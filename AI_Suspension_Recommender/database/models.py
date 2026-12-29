"""Normalized 16-table SQLAlchemy 2.x ORM schema for AI Suspension Recommender.

Tables match Phase 1 SRS Section 8.2:
1.  users
2.  patients
3.  patient_allergies
4.  patient_conditions
5.  patient_medications
6.  pharmaceutical_products
7.  product_ingredients
8.  pharmaceutical_indications
9.  contraindications
10. drug_interactions
11. recommendation_sessions
12. recommendation_results
13. allergy_screening_results
14. interaction_screening_results
15. clinical_reviews
16. audit_logs
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import List, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.connection import Base


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class TimestampMixin:
    """Standard UTC creation and update timestamps."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


# ---------------------------------------------------------------------------
# 1. users
# ---------------------------------------------------------------------------
class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('ADMIN', 'PHARMACIST', 'PHYSICIAN', 'TECHNICIAN', 'AUDITOR')",
            name="ck_users_role",
        ),
        CheckConstraint("failed_login_count >= 0", name="ck_users_failed_logins"),
        Index("ix_users_role", "role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    license_number_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_patients: Mapped[List["Patient"]] = relationship(
        back_populates="creator", foreign_keys="Patient.created_by"
    )
    requested_sessions: Mapped[List["RecommendationSession"]] = relationship(
        back_populates="requester", foreign_keys="RecommendationSession.requested_by"
    )
    clinical_reviews: Mapped[List["ClinicalReview"]] = relationship(
        back_populates="reviewer", foreign_keys="ClinicalReview.reviewer_id"
    )
    audit_logs: Mapped[List["AuditLog"]] = relationship(
        back_populates="actor", foreign_keys="AuditLog.actor_user_id"
    )


# ---------------------------------------------------------------------------
# 2. patients
# ---------------------------------------------------------------------------
class Patient(TimestampMixin, Base):
    __tablename__ = "patients"
    __table_args__ = (
        CheckConstraint(
            "allergy_assessment_status IN ('DOCUMENTED', 'NONE_VERIFIED', 'UNKNOWN')",
            name="ck_patients_allergy_status",
        ),
        CheckConstraint(
            "weight_kg IS NULL OR (weight_kg > 0 AND weight_kg <= 500)",
            name="ck_patients_weight_bounds",
        ),
        CheckConstraint(
            "age_years IS NULL OR (age_years >= 0 AND age_years <= 130)",
            name="ck_patients_age_bounds",
        ),
        Index("ix_patients_active", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_code: Mapped[str] = mapped_column(
        String(40), unique=True, nullable=False, index=True
    )
    display_name_enc: Mapped[str] = mapped_column(Text, nullable=False)
    date_of_birth: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    age_years: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sex: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    weight_kg: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    allergy_assessment_status: Mapped[str] = mapped_column(
        String(25), default="UNKNOWN", nullable=False
    )
    clinical_history_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    clinical_notes_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    consent_recorded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    creator: Mapped["User"] = relationship(
        back_populates="created_patients", foreign_keys=[created_by]
    )
    allergies: Mapped[List["PatientAllergy"]] = relationship(
        back_populates="patient", cascade="all, delete-orphan"
    )
    conditions: Mapped[List["PatientCondition"]] = relationship(
        back_populates="patient", cascade="all, delete-orphan"
    )
    medications: Mapped[List["PatientMedication"]] = relationship(
        back_populates="patient", cascade="all, delete-orphan"
    )
    recommendation_sessions: Mapped[List["RecommendationSession"]] = relationship(
        back_populates="patient"
    )


# ---------------------------------------------------------------------------
# 3. patient_allergies
# ---------------------------------------------------------------------------
class PatientAllergy(TimestampMixin, Base):
    __tablename__ = "patient_allergies"
    __table_args__ = (
        CheckConstraint(
            "allergen_type IN ('API', 'EXCIPIENT', 'CLASS', 'OTHER')",
            name="ck_patient_allergies_type",
        ),
        Index("ix_patient_allergies_lookup", "patient_id", "normalized_allergen"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    allergen_name: Mapped[str] = mapped_column(String(150), nullable=False)
    normalized_allergen: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    allergen_type: Mapped[str] = mapped_column(String(20), default="OTHER", nullable=False)
    reaction_description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    severity: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(25), default="unverified", nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    patient: Mapped["Patient"] = relationship(back_populates="allergies")


# ---------------------------------------------------------------------------
# 4. patient_conditions
# ---------------------------------------------------------------------------
class PatientCondition(TimestampMixin, Base):
    __tablename__ = "patient_conditions"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'resolved')", name="ck_patient_conditions_status"),
        Index("ix_patient_conditions_lookup", "patient_id", "normalized_condition"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    condition_name: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_condition: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    code_system: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    condition_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    patient: Mapped["Patient"] = relationship(back_populates="conditions")


# ---------------------------------------------------------------------------
# 5. patient_medications
# ---------------------------------------------------------------------------
class PatientMedication(TimestampMixin, Base):
    __tablename__ = "patient_medications"
    __table_args__ = (
        Index("ix_patient_medications_active", "patient_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    generic_name: Mapped[str] = mapped_column(String(150), nullable=False)
    normalized_generic: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    brand_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    dosage_form: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    start_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    patient: Mapped["Patient"] = relationship(back_populates="medications")


# ---------------------------------------------------------------------------
# 6. pharmaceutical_products
# ---------------------------------------------------------------------------
class PharmaceuticalProduct(TimestampMixin, Base):
    __tablename__ = "pharmaceutical_products"
    __table_args__ = (
        CheckConstraint(
            "product_status IN ('active', 'inactive', 'draft')",
            name="ck_products_status",
        ),
        CheckConstraint(
            "verification_status IN ('verified', 'unverified', 'demo')",
            name="ck_products_verification_status",
        ),
        Index("ix_products_class_category", "therapeutic_class", "pharmaceutical_category"),
        Index("ix_products_status_verify", "product_status", "verification_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_code: Mapped[str] = mapped_column(
        String(50), unique=True, nullable=False, index=True
    )
    generic_name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    brand_name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    api_name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    therapeutic_class: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    pharmaceutical_category: Mapped[str] = mapped_column(
        String(120), nullable=False, index=True
    )
    strength: Mapped[str] = mapped_column(String(80), nullable=False)
    dosage_form: Mapped[str] = mapped_column(String(100), nullable=False)
    route_of_administration: Mapped[str] = mapped_column(String(80), nullable=False)
    adverse_effects: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    storage_conditions: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    manufacturer: Mapped[Optional[str]] = mapped_column(String(180), nullable=True)
    regulatory_approval_info: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reference_source: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_verification_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(20), default="unverified", nullable=False
    )
    product_status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    excipient_data_complete: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )

    ingredients: Mapped[List["ProductIngredient"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    indications: Mapped[List["PharmaceuticalIndication"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    contraindications: Mapped[List["Contraindication"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


# ---------------------------------------------------------------------------
# 7. product_ingredients
# ---------------------------------------------------------------------------
class ProductIngredient(TimestampMixin, Base):
    __tablename__ = "product_ingredients"
    __table_args__ = (
        CheckConstraint(
            "ingredient_role IN ('API', 'EXCIPIENT', 'ALLERGEN_TAG')",
            name="ck_product_ingredients_role",
        ),
        UniqueConstraint(
            "product_id",
            "normalized_name",
            "ingredient_role",
            name="uq_product_ingredient_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("pharmaceutical_products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ingredient_name: Mapped[str] = mapped_column(String(180), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    ingredient_role: Mapped[str] = mapped_column(String(20), nullable=False)
    allergy_group: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    product: Mapped["PharmaceuticalProduct"] = relationship(back_populates="ingredients")


# ---------------------------------------------------------------------------
# 8. pharmaceutical_indications
# ---------------------------------------------------------------------------
class PharmaceuticalIndication(TimestampMixin, Base):
    __tablename__ = "pharmaceutical_indications"
    __table_args__ = (
        UniqueConstraint(
            "product_id",
            "normalized_indication",
            name="uq_product_indication",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("pharmaceutical_products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    indication_text: Mapped[str] = mapped_column(String(250), nullable=False)
    normalized_indication: Mapped[str] = mapped_column(
        String(250), nullable=False, index=True
    )
    approval_status: Mapped[str] = mapped_column(
        String(30), default="unverified", nullable=False
    )
    reference_source: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    product: Mapped["PharmaceuticalProduct"] = relationship(back_populates="indications")


# ---------------------------------------------------------------------------
# 9. contraindications
# ---------------------------------------------------------------------------
class Contraindication(TimestampMixin, Base):
    __tablename__ = "contraindications"
    __table_args__ = (
        CheckConstraint(
            "severity IN ('ABSOLUTE', 'RELATIVE')",
            name="ck_contraindications_severity",
        ),
        UniqueConstraint(
            "product_id",
            "normalized_condition",
            name="uq_product_contraindication",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("pharmaceutical_products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    condition_text: Mapped[str] = mapped_column(String(250), nullable=False)
    normalized_condition: Mapped[str] = mapped_column(
        String(250), nullable=False, index=True
    )
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    explanation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reference_source: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    product: Mapped["PharmaceuticalProduct"] = relationship(
        back_populates="contraindications"
    )


# ---------------------------------------------------------------------------
# 10. drug_interactions
# ---------------------------------------------------------------------------
class DrugInteraction(TimestampMixin, Base):
    __tablename__ = "drug_interactions"
    __table_args__ = (
        CheckConstraint(
            "drug_a_normalized <= drug_b_normalized",
            name="ck_drug_interactions_canonical_order",
        ),
        UniqueConstraint(
            "drug_a_normalized",
            "drug_b_normalized",
            name="uq_drug_interaction_pair",
        ),
        CheckConstraint(
            "verification_status IN ('verified', 'unverified', 'demo')",
            name="ck_drug_interactions_verification",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drug_a_normalized: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    drug_b_normalized: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    severity_level: Mapped[str] = mapped_column(String(60), nullable=False)
    clinical_effect: Mapped[str] = mapped_column(Text, nullable=False)
    mechanism: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    management_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evidence_source: Mapped[str] = mapped_column(Text, nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(20), default="unverified", nullable=False
    )
    last_verified_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)


# ---------------------------------------------------------------------------
# 11. recommendation_sessions
# ---------------------------------------------------------------------------
class RecommendationSession(TimestampMixin, Base):
    __tablename__ = "recommendation_sessions"
    __table_args__ = (
        CheckConstraint(
            "overall_status IN ("
            "'Pending review', "
            "'Approved by professional', "
            "'Rejected by professional', "
            "'Requires additional information'"
            ")",
            name="ck_rec_sessions_status",
        ),
        Index("ix_rec_sessions_patient_status", "patient_id", "overall_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_code: Mapped[str] = mapped_column(
        String(50), unique=True, nullable=False, index=True
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    requested_by: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    indication_input: Mapped[str] = mapped_column(String(250), nullable=False)
    formulation_constraints_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    input_snapshot_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(50), nullable=False)
    weight_profile_version: Mapped[str] = mapped_column(String(60), nullable=False)
    overall_status: Mapped[str] = mapped_column(
        String(40), default="Pending review", nullable=False, index=True
    )
    has_safety_alerts: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_demo_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    patient: Mapped["Patient"] = relationship(back_populates="recommendation_sessions")
    requester: Mapped["User"] = relationship(
        back_populates="requested_sessions", foreign_keys=[requested_by]
    )
    results: Mapped[List["RecommendationResult"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    allergy_screenings: Mapped[List["AllergyScreeningResult"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    interaction_screenings: Mapped[List["InteractionScreeningResult"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    clinical_reviews: Mapped[List["ClinicalReview"]] = relationship(
        back_populates="session"
    )


# ---------------------------------------------------------------------------
# 12. recommendation_results
# ---------------------------------------------------------------------------
class RecommendationResult(Base):
    __tablename__ = "recommendation_results"
    __table_args__ = (
        CheckConstraint(
            "eligibility_status IN ('ELIGIBLE', 'FLAGGED', 'EXCLUDED')",
            name="ck_rec_results_eligibility",
        ),
        CheckConstraint(
            "total_score IS NULL OR (total_score >= 0.0 AND total_score <= 1.0)",
            name="ck_rec_results_score_range",
        ),
        CheckConstraint(
            "eligibility_status != 'EXCLUDED' OR (rank_position IS NULL AND total_score IS NULL)",
            name="ck_rec_results_excluded_not_ranked",
        ),
        UniqueConstraint("session_id", "product_id", name="uq_session_product_result"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("recommendation_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("pharmaceutical_products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    eligibility_status: Mapped[str] = mapped_column(String(20), nullable=False)
    rank_position: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    score_breakdown_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    allergy_outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    interaction_summary_outcome: Mapped[str] = mapped_column(String(50), nullable=False)
    contraindication_outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    explanation_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    evidence_reference: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    verification_status_snapshot: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    session: Mapped["RecommendationSession"] = relationship(back_populates="results")
    product: Mapped["PharmaceuticalProduct"] = relationship()


# ---------------------------------------------------------------------------
# 13. allergy_screening_results
# ---------------------------------------------------------------------------
class AllergyScreeningResult(Base):
    __tablename__ = "allergy_screening_results"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ("
            "'CONFIRMED_INGREDIENT_MATCH', "
            "'POTENTIAL_INGREDIENT_MATCH', "
            "'INFORMATION_UNAVAILABLE', "
            "'NO_DOCUMENTED_MATCH'"
            ")",
            name="ck_allergy_screening_outcome",
        ),
        CheckConstraint(
            "match_type IN ('EXACT', 'SYNONYM', 'CLASS', 'EXCIPIENT', 'NONE')",
            name="ck_allergy_screening_match_type",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("recommendation_sessions.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("pharmaceutical_products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    patient_allergy_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("patient_allergies.id", ondelete="SET NULL"), nullable=True
    )
    matched_ingredient_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("product_ingredients.id", ondelete="SET NULL"), nullable=True
    )
    match_type: Mapped[str] = mapped_column(String(20), nullable=False)
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    warning_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    checked_by: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    session: Mapped[Optional["RecommendationSession"]] = relationship(
        back_populates="allergy_screenings"
    )


# ---------------------------------------------------------------------------
# 14. interaction_screening_results
# ---------------------------------------------------------------------------
class InteractionScreeningResult(Base):
    __tablename__ = "interaction_screening_results"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ("
            "'INTERACTION_FOUND', "
            "'NO_RECORDED_INTERACTION_DB_CHECKED', "
            "'INTERACTION_DATA_INSUFFICIENT'"
            ")",
            name="ck_interaction_screening_outcome",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("recommendation_sessions.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    patient_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("patients.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    product_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("pharmaceutical_products.id", ondelete="RESTRICT"), nullable=True
    )
    drug_a: Mapped[str] = mapped_column(String(150), nullable=False)
    drug_b: Mapped[str] = mapped_column(String(150), nullable=False)
    interaction_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("drug_interactions.id", ondelete="SET NULL"), nullable=True
    )
    severity_level: Mapped[str] = mapped_column(String(60), nullable=False)
    outcome: Mapped[str] = mapped_column(String(50), nullable=False)
    explanation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evidence_source: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    checked_by: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    session: Mapped[Optional["RecommendationSession"]] = relationship(
        back_populates="interaction_screenings"
    )


# ---------------------------------------------------------------------------
# 15. clinical_reviews (append-only)
# ---------------------------------------------------------------------------
class ClinicalReview(Base):
    __tablename__ = "clinical_reviews"
    __table_args__ = (
        CheckConstraint(
            "decision IN ("
            "'Approved by professional', "
            "'Rejected by professional', "
            "'Requires additional information'"
            ")",
            name="ck_clinical_reviews_decision",
        ),
        Index("ix_clinical_reviews_session_time", "session_id", "reviewed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("recommendation_sessions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reviewer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    decision: Mapped[str] = mapped_column(String(40), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    selected_product_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("pharmaceutical_products.id", ondelete="RESTRICT"), nullable=True
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    session: Mapped["RecommendationSession"] = relationship(
        back_populates="clinical_reviews"
    )
    reviewer: Mapped["User"] = relationship(
        back_populates="clinical_reviews", foreign_keys=[reviewer_id]
    )


# ---------------------------------------------------------------------------
# 16. audit_logs (append-only)
# ---------------------------------------------------------------------------
class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('SUCCESS', 'DENIED', 'FAILURE')",
            name="ck_audit_logs_outcome",
        ),
        Index("ix_audit_logs_action_time", "action_type", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_uuid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    actor_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_role: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    action_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    entity_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    outcome: Mapped[str] = mapped_column(String(15), nullable=False)
    summary_metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False, index=True
    )

    actor: Mapped[Optional["User"]] = relationship(
        back_populates="audit_logs", foreign_keys=[actor_user_id]
    )
