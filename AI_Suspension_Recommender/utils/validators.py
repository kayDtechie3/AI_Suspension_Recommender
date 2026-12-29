"""Shared clinical/domain enumerations and Pydantic v2 validation schemas."""

from __future__ import annotations

import re
from datetime import date
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class UserRole(str, Enum):
    """System RBAC roles defined in Phase 1 SRS Section 4."""

    ADMIN = "ADMIN"
    PHARMACIST = "PHARMACIST"
    PHYSICIAN = "PHYSICIAN"
    TECHNICIAN = "TECHNICIAN"
    AUDITOR = "AUDITOR"


class AllergyAssessmentStatus(str, Enum):
    """Distinguishes verified absence of allergies from missing documentation."""

    DOCUMENTED = "DOCUMENTED"
    NONE_VERIFIED = "NONE_VERIFIED"
    UNKNOWN = "UNKNOWN"


class AllergenType(str, Enum):
    API = "API"
    EXCIPIENT = "EXCIPIENT"
    CLASS = "CLASS"
    OTHER = "OTHER"


class AllergyOutcome(str, Enum):
    """Four mandatory allergy screening states."""

    CONFIRMED_INGREDIENT_MATCH = "CONFIRMED_INGREDIENT_MATCH"
    POTENTIAL_INGREDIENT_MATCH = "POTENTIAL_INGREDIENT_MATCH"
    INFORMATION_UNAVAILABLE = "INFORMATION_UNAVAILABLE"
    NO_DOCUMENTED_MATCH = "NO_DOCUMENTED_MATCH"


class MatchType(str, Enum):
    EXACT = "EXACT"
    SYNONYM = "SYNONYM"
    CLASS = "CLASS"
    EXCIPIENT = "EXCIPIENT"
    NONE = "NONE"


class InteractionOutcome(str, Enum):
    INTERACTION_FOUND = "INTERACTION_FOUND"
    NO_RECORDED_INTERACTION_DB_CHECKED = "NO_RECORDED_INTERACTION_DB_CHECKED"
    INTERACTION_DATA_INSUFFICIENT = "INTERACTION_DATA_INSUFFICIENT"


class ContraindicationSeverity(str, Enum):
    ABSOLUTE = "ABSOLUTE"
    RELATIVE = "RELATIVE"


class ProductStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    DRAFT = "draft"


class VerificationStatus(str, Enum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    DEMO = "demo"


class IngredientRole(str, Enum):
    API = "API"
    EXCIPIENT = "EXCIPIENT"
    ALLERGEN_TAG = "ALLERGEN_TAG"


class EligibilityStatus(str, Enum):
    ELIGIBLE = "ELIGIBLE"
    FLAGGED = "FLAGGED"
    EXCLUDED = "EXCLUDED"


class ReviewDecision(str, Enum):
    """Exact clinical workflow statuses mandated by specification."""

    PENDING_REVIEW = "Pending review"
    APPROVED = "Approved by professional"
    REJECTED = "Rejected by professional"
    REQUIRES_MORE_INFO = "Requires additional information"


class AuditOutcome(str, Enum):
    SUCCESS = "SUCCESS"
    DENIED = "DENIED"
    FAILURE = "FAILURE"


_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,50}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_password_strength(password: str) -> str:
    """Enforce healthcare-appropriate password complexity rules."""
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters long.")
    if not re.search(r"[A-Z]", password):
        raise ValueError("Password must include at least one uppercase letter.")
    if not re.search(r"[a-z]", password):
        raise ValueError("Password must include at least one lowercase letter.")
    if not re.search(r"\d", password):
        raise ValueError("Password must include at least one digit.")
    if not re.search(r"[^A-Za-z0-9]", password):
        raise ValueError("Password must include at least one special character.")
    return password


class UserCreateSchema(BaseModel):
    """Validated payload for creating a new system user."""

    model_config = ConfigDict(str_strip_whitespace=True)

    username: str = Field(..., min_length=3, max_length=50)
    email: str = Field(..., min_length=5, max_length=120)
    full_name: str = Field(..., min_length=2, max_length=120)
    role: UserRole
    password: str = Field(..., min_length=10, max_length=128)
    license_number: Optional[str] = Field(default=None, max_length=80)

    @field_validator("username")
    @classmethod
    def check_username(cls, value: str) -> str:
        if not _USERNAME_RE.match(value):
            raise ValueError(
                "Username may contain only letters, numbers, '.', '_', and '-'."
            )
        return value.lower()

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        lowered = value.lower()
        if not _EMAIL_RE.match(lowered):
            raise ValueError("Invalid email address format.")
        return lowered

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return validate_password_strength(value)


class LoginSchema(BaseModel):
    """Validated login credential payload."""

    model_config = ConfigDict(str_strip_whitespace=True)

    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        return value.lower()


# ---------------------------------------------------------------------------
# Phase 3: Patient & Pharmaceutical Pydantic v2 Schemas
# ---------------------------------------------------------------------------


class PatientCreateSchema(BaseModel):
    """Validated payload for registering a new patient."""

    model_config = ConfigDict(str_strip_whitespace=True)

    patient_code: str = Field(..., min_length=3, max_length=40)
    display_name_or_pseudonym: str = Field(..., min_length=2, max_length=120)
    date_of_birth: Optional[date] = None
    age_years: Optional[float] = Field(default=None, ge=0.0, le=130.0)
    sex: Optional[str] = Field(default=None, max_length=30)
    weight_kg: Optional[float] = Field(default=None, gt=0.0, le=500.0)
    allergy_assessment_status: AllergyAssessmentStatus = AllergyAssessmentStatus.UNKNOWN
    clinical_history: Optional[str] = Field(default=None, max_length=4000)
    clinical_notes: Optional[str] = Field(default=None, max_length=4000)
    consent_recorded: bool = False

    @field_validator("patient_code")
    @classmethod
    def validate_patient_code(cls, value: str) -> str:
        cleaned = value.upper()
        if not re.match(r"^[A-Z0-9][A-Z0-9\-_]{2,39}$", cleaned):
            raise ValueError(
                "Patient code must contain only uppercase letters, digits, '-' or '_'."
            )
        return cleaned

    @field_validator("date_of_birth")
    @classmethod
    def validate_dob(cls, value: Optional[date]) -> Optional[date]:
        if value is not None and value > date.today():
            raise ValueError("Date of birth cannot be in the future.")
        return value


class PatientUpdateSchema(BaseModel):
    """Validated partial update payload for existing patients."""

    model_config = ConfigDict(str_strip_whitespace=True)

    display_name_or_pseudonym: Optional[str] = Field(default=None, min_length=2, max_length=120)
    date_of_birth: Optional[date] = None
    age_years: Optional[float] = Field(default=None, ge=0.0, le=130.0)
    sex: Optional[str] = Field(default=None, max_length=30)
    weight_kg: Optional[float] = Field(default=None, gt=0.0, le=500.0)
    allergy_assessment_status: Optional[AllergyAssessmentStatus] = None
    clinical_history: Optional[str] = Field(default=None, max_length=4000)
    clinical_notes: Optional[str] = Field(default=None, max_length=4000)
    consent_recorded: Optional[bool] = None

    @field_validator("date_of_birth")
    @classmethod
    def validate_dob(cls, value: Optional[date]) -> Optional[date]:
        if value is not None and value > date.today():
            raise ValueError("Date of birth cannot be in the future.")
        return value


class PatientAllergySchema(BaseModel):
    """Validated patient allergy entry."""

    model_config = ConfigDict(str_strip_whitespace=True)

    allergen_name: str = Field(..., min_length=2, max_length=150)
    allergen_type: AllergenType = AllergenType.OTHER
    reaction_description: Optional[str] = Field(default=None, max_length=1000)
    severity: Optional[str] = Field(default=None, max_length=40)
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED


class PatientConditionSchema(BaseModel):
    """Validated patient medical condition entry."""

    model_config = ConfigDict(str_strip_whitespace=True)

    condition_name: str = Field(..., min_length=2, max_length=200)
    code_system: Optional[str] = Field(default=None, max_length=40)
    condition_code: Optional[str] = Field(default=None, max_length=40)
    status: str = Field(default="active", pattern="^(active|resolved)$")
    notes: Optional[str] = Field(default=None, max_length=1000)


class PatientMedicationSchema(BaseModel):
    """Validated current/historical medication entry."""

    model_config = ConfigDict(str_strip_whitespace=True)

    generic_name: str = Field(..., min_length=2, max_length=150)
    brand_name: Optional[str] = Field(default=None, max_length=150)
    dosage_form: Optional[str] = Field(default=None, max_length=80)
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    is_active: bool = True

    @field_validator("end_date")
    @classmethod
    def validate_dates(cls, value: Optional[date], info) -> Optional[date]:
        start = info.data.get("start_date")
        if value is not None and start is not None and value < start:
            raise ValueError("Medication end date cannot precede start date.")
        return value


class ProductIngredientSchema(BaseModel):
    """Validated ingredient/excipient/allergen tag belonging to a product."""

    model_config = ConfigDict(str_strip_whitespace=True)

    ingredient_name: str = Field(..., min_length=2, max_length=180)
    ingredient_role: IngredientRole
    allergy_group: Optional[str] = Field(default=None, max_length=120)


class ProductIndicationSchema(BaseModel):
    """Validated approved/demo indication entry."""

    model_config = ConfigDict(str_strip_whitespace=True)

    indication_text: str = Field(..., min_length=2, max_length=250)
    approval_status: str = Field(default="unverified", max_length=30)
    reference_source: Optional[str] = Field(default=None, max_length=500)


class ContraindicationSchema(BaseModel):
    """Validated product contraindication entry."""

    model_config = ConfigDict(str_strip_whitespace=True)

    condition_text: str = Field(..., min_length=2, max_length=250)
    severity: ContraindicationSeverity = ContraindicationSeverity.RELATIVE
    explanation: Optional[str] = Field(default=None, max_length=1000)
    reference_source: Optional[str] = Field(default=None, max_length=500)


class PharmaceuticalProductCreateSchema(BaseModel):
    """Validated payload for adding a pharmaceutical suspension product."""

    model_config = ConfigDict(str_strip_whitespace=True)

    product_code: str = Field(..., min_length=3, max_length=50)
    generic_name: str = Field(..., min_length=2, max_length=180)
    brand_name: str = Field(..., min_length=2, max_length=180)
    api_name: str = Field(..., min_length=2, max_length=180)
    therapeutic_class: str = Field(..., min_length=2, max_length=120)
    pharmaceutical_category: str = Field(..., min_length=2, max_length=120)
    strength: str = Field(..., min_length=1, max_length=80)
    dosage_form: str = Field(..., min_length=2, max_length=100)
    route_of_administration: str = Field(..., min_length=2, max_length=80)
    adverse_effects: Optional[str] = Field(default=None, max_length=2000)
    storage_conditions: Optional[str] = Field(default=None, max_length=500)
    manufacturer: Optional[str] = Field(default=None, max_length=180)
    regulatory_approval_info: Optional[str] = Field(default=None, max_length=1000)
    reference_source: Optional[str] = Field(default=None, max_length=1000)
    last_verification_date: Optional[date] = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    product_status: ProductStatus = ProductStatus.DRAFT
    excipient_data_complete: bool = False
    ingredients: List[ProductIngredientSchema] = Field(default_factory=list)
    indications: List[ProductIndicationSchema] = Field(default_factory=list)
    contraindications: List[ContraindicationSchema] = Field(default_factory=list)

    @field_validator("product_code")
    @classmethod
    def validate_product_code(cls, value: str) -> str:
        cleaned = value.upper()
        if not re.match(r"^[A-Z0-9][A-Z0-9\-_]{2,49}$", cleaned):
            raise ValueError(
                "Product code must contain only uppercase letters, digits, '-' or '_'."
            )
        return cleaned


class PharmaceuticalProductUpdateSchema(BaseModel):
    """Validated partial update payload for pharmaceutical products."""

    model_config = ConfigDict(str_strip_whitespace=True)

    generic_name: Optional[str] = Field(default=None, min_length=2, max_length=180)
    brand_name: Optional[str] = Field(default=None, min_length=2, max_length=180)
    api_name: Optional[str] = Field(default=None, min_length=2, max_length=180)
    therapeutic_class: Optional[str] = Field(default=None, min_length=2, max_length=120)
    pharmaceutical_category: Optional[str] = Field(default=None, min_length=2, max_length=120)
    strength: Optional[str] = Field(default=None, min_length=1, max_length=80)
    dosage_form: Optional[str] = Field(default=None, min_length=2, max_length=100)
    route_of_administration: Optional[str] = Field(default=None, min_length=2, max_length=80)
    adverse_effects: Optional[str] = Field(default=None, max_length=2000)
    storage_conditions: Optional[str] = Field(default=None, max_length=500)
    manufacturer: Optional[str] = Field(default=None, max_length=180)
    regulatory_approval_info: Optional[str] = Field(default=None, max_length=1000)
    reference_source: Optional[str] = Field(default=None, max_length=1000)
    last_verification_date: Optional[date] = None
    verification_status: Optional[VerificationStatus] = None
    product_status: Optional[ProductStatus] = None
    excipient_data_complete: Optional[bool] = None
    ingredients: Optional[List[ProductIngredientSchema]] = None
    indications: Optional[List[ProductIndicationSchema]] = None
    contraindications: Optional[List[ContraindicationSchema]] = None


class DrugInteractionSchema(BaseModel):
    """Validated pairwise drug interaction reference entry."""

    model_config = ConfigDict(str_strip_whitespace=True)

    drug_a: str = Field(..., min_length=2, max_length=150)
    drug_b: str = Field(..., min_length=2, max_length=150)
    severity_level: str = Field(..., min_length=2, max_length=60)
    clinical_effect: str = Field(..., min_length=4, max_length=1500)
    mechanism: Optional[str] = Field(default=None, max_length=1000)
    management_note: Optional[str] = Field(default=None, max_length=1000)
    evidence_source: str = Field(..., min_length=3, max_length=500)
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    last_verified_date: Optional[date] = None
