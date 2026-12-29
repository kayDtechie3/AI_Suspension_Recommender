"""Allergy detection and excipient safety screening engine (Module 5).

Implements the mandatory 4-state allergy outcome taxonomy with strict worst-case
precedence and never treats missing allergy or excipient data as proof of safety.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from database.database_manager import DatabaseManager
from database.models import (
    AllergyScreeningResult,
    Patient,
    PatientAllergy,
    PharmaceuticalProduct,
    ProductIngredient,
)
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext
from utils.security import normalize_text
from utils.validators import AllergyAssessmentStatus, AllergyOutcome, AuditOutcome, IngredientRole, MatchType

logger = logging.getLogger("ai_suspension.safety")

OUTCOME_PRECEDENCE: Dict[AllergyOutcome, int] = {
    AllergyOutcome.NO_DOCUMENTED_MATCH: 0,
    AllergyOutcome.INFORMATION_UNAVAILABLE: 1,
    AllergyOutcome.POTENTIAL_INGREDIENT_MATCH: 2,
    AllergyOutcome.CONFIRMED_INGREDIENT_MATCH: 3,
}


def worst_allergy_outcome(outcomes: Sequence[AllergyOutcome]) -> AllergyOutcome:
    """Return the highest-severity allergy outcome using strict precedence."""
    if not outcomes:
        return AllergyOutcome.INFORMATION_UNAVAILABLE
    return max(outcomes, key=lambda o: OUTCOME_PRECEDENCE.get(o, 1))


@dataclass
class AllergyMatchFinding:
    """Single finding produced when comparing patient allergies to a product."""

    outcome: AllergyOutcome
    match_type: MatchType
    message: str
    patient_allergy_id: Optional[int] = None
    allergen_name: Optional[str] = None
    matched_ingredient_id: Optional[int] = None
    matched_ingredient_name: Optional[str] = None
    ingredient_role: Optional[str] = None


@dataclass
class AllergyScreeningReport:
    """Aggregate allergy screening report for one patient-product evaluation."""

    patient_id: int
    product_id: int
    product_code: str
    overall_outcome: AllergyOutcome
    findings: List[AllergyMatchFinding] = field(default_factory=list)
    data_gaps: List[str] = field(default_factory=list)

    @property
    def is_hard_exclusion(self) -> bool:
        """True only for confirmed ingredient matches blocking automatic promotion."""
        return self.overall_outcome == AllergyOutcome.CONFIRMED_INGREDIENT_MATCH

    @property
    def requires_review_flag(self) -> bool:
        """True when outcome is potential match or information unavailable."""
        return self.overall_outcome in (
            AllergyOutcome.POTENTIAL_INGREDIENT_MATCH,
            AllergyOutcome.INFORMATION_UNAVAILABLE,
        )


class AllergenSynonymDictionary:
    """Loads configurable allergen synonym and class mappings from JSON."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.synonyms: Dict[str, Set[str]] = {}
        self.classes: Dict[str, str] = {}
        self.load_error: Optional[str] = None

        if path is not None:
            self._load(path)

    def _load(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            self.load_error = f"Could not load allergen synonyms from {path}: {exc}"
            logger.warning(self.load_error)
            return

        # Build bidirectional normalized synonym lookup.
        for head, aliases in (raw.get("synonyms") or {}).items():
            head_norm = normalize_text(head)
            if not head_norm:
                continue
            group = self.synonyms.setdefault(head_norm, set())
            for alias in aliases or []:
                alias_norm = normalize_text(alias)
                if not alias_norm:
                    continue
                group.add(alias_norm)
                self.synonyms.setdefault(alias_norm, set()).add(head_norm)

        for term, cls_name in (raw.get("classes") or {}).items():
            t_norm = normalize_text(term)
            c_norm = normalize_text(cls_name)
            if t_norm and c_norm:
                self.classes[t_norm] = c_norm

    def expand_synonyms(self, normalized_term: str) -> Set[str]:
        """Return direct normalized synonyms for a term."""
        return set(self.synonyms.get(normalized_term, set()))

    def allergen_class(self, normalized_term: str) -> Optional[str]:
        """Return configured allergen class label, if mapped."""
        return self.classes.get(normalized_term)


def _match_pair(
    allergy_norm: str,
    ingredient_norm: str,
    ingredient_role: str,
    allergy_group: Optional[str],
    dictionary: AllergenSynonymDictionary,
) -> Optional[Tuple[AllergyOutcome, MatchType, str]]:
    """Evaluate a single (patient allergy, product ingredient) pair."""
    if not allergy_norm or not ingredient_norm:
        return None

    # 1. Exact ingredient match (API, excipient, or allergen tag).
    if allergy_norm == ingredient_norm:
        if ingredient_role == IngredientRole.EXCIPIENT.value:
            return (
                AllergyOutcome.CONFIRMED_INGREDIENT_MATCH,
                MatchType.EXCIPIENT,
                "Exact match between documented allergy and listed product excipient.",
            )
        return (
            AllergyOutcome.CONFIRMED_INGREDIENT_MATCH,
            MatchType.EXACT,
            f"Exact match between documented allergy and product {ingredient_role.lower()}.",
        )

    # 2. Bidirectional synonym match.
    allergen_syns = dictionary.expand_synonyms(allergy_norm)
    ingredient_syns = dictionary.expand_synonyms(ingredient_norm)
    if ingredient_norm in allergen_syns or allergy_norm in ingredient_syns:
        return (
            AllergyOutcome.POTENTIAL_INGREDIENT_MATCH,
            MatchType.SYNONYM,
            "Known synonym match detected between documented allergy and product ingredient.",
        )

    # 3. Allergen class / allergy_group match.
    group_norm = normalize_text(allergy_group)
    if group_norm and (
        group_norm == allergy_norm
        or group_norm in allergen_syns
        or dictionary.allergen_class(allergy_norm) == group_norm
    ):
        return (
            AllergyOutcome.POTENTIAL_INGREDIENT_MATCH,
            MatchType.CLASS,
            "Allergen class/tag match detected for documented allergy.",
        )

    allergen_cls = dictionary.allergen_class(allergy_norm)
    ingredient_cls = dictionary.allergen_class(ingredient_norm)
    if allergen_cls and ingredient_cls and allergen_cls == ingredient_cls:
        return (
            AllergyOutcome.POTENTIAL_INGREDIENT_MATCH,
            MatchType.CLASS,
            f"Shared allergen class '{allergen_cls}' detected.",
        )

    # 4. Whole-token overlap for compound names (e.g., "sodium benzoate" vs "benzoate").
    a_tokens = {t for t in allergy_norm.split() if len(t) >= 4}
    i_tokens = {t for t in ingredient_norm.split() if len(t) >= 4}
    if a_tokens and i_tokens and (a_tokens & i_tokens):
        shared = ", ".join(sorted(a_tokens & i_tokens))
        return (
            AllergyOutcome.POTENTIAL_INGREDIENT_MATCH,
            MatchType.SYNONYM,
            f"Shared chemical token match ({shared}) requires clinical verification.",
        )

    return None


class SafetyChecker:
    """Evaluates patient allergies against pharmaceutical suspension ingredients."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        auth_service: AuthenticationService,
        audit_logger: AuditLogger,
        synonyms_path: Optional[Path] = None,
    ) -> None:
        self._db = db_manager
        self._auth = auth_service
        self._audit = audit_logger
        self._dictionary = AllergenSynonymDictionary(synonyms_path)

    def evaluate_objects(
        self,
        patient: Patient,
        active_allergies: Sequence[PatientAllergy],
        product: PharmaceuticalProduct,
        ingredients: Sequence[ProductIngredient],
    ) -> AllergyScreeningReport:
        """Pure-Python evaluation callable by both standalone UI and RecommendationEngine."""
        findings: List[AllergyMatchFinding] = []
        data_gaps: List[str] = []

        if self._dictionary.load_error:
            data_gaps.append("Allergen synonym dictionary unavailable; exact matching only.")

        assessment_status = patient.allergy_assessment_status or AllergyAssessmentStatus.UNKNOWN.value
        if assessment_status == AllergyAssessmentStatus.UNKNOWN.value:
            data_gaps.append(
                "Patient allergy assessment status is UNKNOWN (missing documentation)."
            )
        elif assessment_status == AllergyAssessmentStatus.DOCUMENTED.value and not active_allergies:
            data_gaps.append(
                "Patient allergy status is DOCUMENTED, but no active allergy entries are listed."
            )

        if not product.excipient_data_complete:
            data_gaps.append(
                f"Excipient data is incomplete for product '{product.product_code}'."
            )

        # Build candidate ingredient pool (always includes product.api_name).
        ing_pool: List[Tuple[Optional[int], str, str, str, Optional[str]]] = [
            (
                ing.id,
                ing.ingredient_name,
                ing.normalized_name or normalize_text(ing.ingredient_name),
                ing.ingredient_role,
                ing.allergy_group,
            )
            for ing in ingredients
        ]
        api_norm = normalize_text(product.api_name)
        if api_norm and not any(item[2] == api_norm for item in ing_pool):
            ing_pool.append((None, product.api_name, api_norm, IngredientRole.API.value, None))

        if not ing_pool:
            data_gaps.append(f"No structured ingredients recorded for '{product.product_code}'.")

        for allergy in active_allergies:
            a_norm = allergy.normalized_allergen or normalize_text(allergy.allergen_name)
            for ing_id, ing_name, ing_norm, ing_role, allergy_group in ing_pool:
                match = _match_pair(
                    a_norm, ing_norm, ing_role, allergy_group, self._dictionary
                )
                if match is not None:
                    outcome, match_type, msg = match
                    findings.append(
                        AllergyMatchFinding(
                            outcome=outcome,
                            match_type=match_type,
                            message=(
                                f"{msg} Allergy: '{allergy.allergen_name}' vs "
                                f"Product ingredient: '{ing_name}' ({ing_role})."
                            ),
                            patient_allergy_id=allergy.id,
                            allergen_name=allergy.allergen_name,
                            matched_ingredient_id=ing_id,
                            matched_ingredient_name=ing_name,
                            ingredient_role=ing_role,
                        )
                    )

        if findings:
            overall = worst_allergy_outcome([f.outcome for f in findings])
        elif data_gaps:
            overall = AllergyOutcome.INFORMATION_UNAVAILABLE
            findings.append(
                AllergyMatchFinding(
                    outcome=AllergyOutcome.INFORMATION_UNAVAILABLE,
                    match_type=MatchType.NONE,
                    message="Safety cannot be confirmed: " + " ".join(data_gaps),
                )
            )
        else:
            overall = AllergyOutcome.NO_DOCUMENTED_MATCH
            findings.append(
                AllergyMatchFinding(
                    outcome=AllergyOutcome.NO_DOCUMENTED_MATCH,
                    match_type=MatchType.NONE,
                    message=(
                        "No documented match found against active patient allergies and "
                        "listed product ingredients. Verify clinically for unrecorded allergies."
                    ),
                )
            )

        return AllergyScreeningReport(
            patient_id=patient.id,
            product_id=product.id,
            product_code=product.product_code,
            overall_outcome=overall,
            findings=findings,
            data_gaps=data_gaps,
        )

    def persist_report(
        self,
        report: AllergyScreeningReport,
        checked_by_user_id: int,
        session_id: Optional[int] = None,
        db_session=None,
    ) -> List[AllergyScreeningResult]:
        """Persist allergy screening findings to allergy_screening_results."""
        rows: List[AllergyScreeningResult] = []
        for finding in report.findings:
            row = AllergyScreeningResult(
                session_id=session_id,
                patient_id=report.patient_id,
                product_id=report.product_id,
                patient_allergy_id=finding.patient_allergy_id,
                matched_ingredient_id=finding.matched_ingredient_id,
                match_type=finding.match_type.value,
                outcome=finding.outcome.value,
                warning_message=finding.message,
                checked_by=checked_by_user_id,
            )
            rows.append(row)

        if db_session is not None:
            db_session.add_all(rows)
            db_session.flush()
            return rows

        with self._db.session() as local_session:
            local_session.add_all(rows)
            local_session.flush()
            return rows

    def screen_patient_product(
        self,
        patient_id: int,
        product_id: int,
        actor: SessionContext,
        persist: bool = True,
    ) -> AllergyScreeningReport:
        """Standalone authenticated allergy check between one patient and one product."""
        active_actor = self._auth.require_permission(
            actor, "safety:execute", entity_type="allergy_screening_results"
        )
        with self._db.session() as db_session:
            patient = db_session.scalar(
                select(Patient)
                .options(selectinload(Patient.allergies))
                .where(Patient.id == patient_id)
            )
            if patient is None:
                raise LookupError(f"Patient ID {patient_id} not found.")

            product = db_session.scalar(
                select(PharmaceuticalProduct)
                .options(selectinload(PharmaceuticalProduct.ingredients))
                .where(PharmaceuticalProduct.id == product_id)
            )
            if product is None:
                raise LookupError(f"Product ID {product_id} not found.")

            active_allergies = [a for a in patient.allergies if a.is_active]
            report = self.evaluate_objects(
                patient=patient,
                active_allergies=active_allergies,
                product=product,
                ingredients=list(product.ingredients),
            )
            if persist:
                self.persist_report(
                    report=report,
                    checked_by_user_id=active_actor.user_id,
                    session_id=None,
                    db_session=db_session,
                )
            self._audit.log(
                action_type="SAFETY_ALLERGY_CHECK",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="pharmaceutical_products",
                entity_id=product.id,
                metadata={
                    "patient_id": patient.id,
                    "overall_outcome": report.overall_outcome.value,
                    "finding_count": len(report.findings),
                },
                session=db_session,
            )
            return report
