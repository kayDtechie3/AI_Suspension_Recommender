"""12-step pharmaceutical suspension recommendation engine (Module 4).

Strictly separates clinical eligibility and Hard Safety Gates from ranking.
No ranking score—rule-based or ML-assisted—can ever promote a safety-excluded
candidate.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from config.settings import Settings
from database.models import (
    Patient,
    PharmaceuticalProduct,
)
from modules.contraindication_checker import (
    ContraindicationChecker,
    ContraindicationScreeningReport,
)
from modules.explanation_engine import CandidateExplanation, ExplanationEngine
from modules.interaction_checker import InteractionChecker, InteractionScreeningReport
from modules.safety_checker import AllergyScreeningReport, SafetyChecker
from utils.security import normalize_text
from utils.validators import (
    AllergyAssessmentStatus,
    AllergyOutcome,
    EligibilityStatus,
    IngredientRole,
    VerificationStatus,
)


class MissingClinicalInfoError(ValueError):
    """Raised at Step 2 when mandatory information is missing or invalid."""

    def __init__(self, missing_items: Sequence[str]) -> None:
        self.missing_items = list(missing_items)
        super().__init__(
            "Cannot generate recommendations — missing or invalid clinical input: "
            + "; ".join(self.missing_items)
        )


@dataclass
class FormulationConstraints:
    """Optional formulation filters supplied by the requesting clinician."""

    dosage_form: Optional[str] = None
    route_of_administration: Optional[str] = None
    avoid_excipients: List[str] = field(default_factory=list)
    preferred_strength_substring: Optional[str] = None


@dataclass
class RecommendationRequest:
    """Validated input bundle for Step 1 of the recommendation workflow."""

    patient_id: int
    indication: str
    formulation_constraints: FormulationConstraints = field(
        default_factory=FormulationConstraints
    )
    include_demo_products: bool = True
    require_known_allergy_status: bool = False


@dataclass
class CandidateFeatures:
    """Normalized [0, 1] criteria scores passed to a ranking strategy."""

    indication_match: float
    verification_freshness: float
    formulation_suitability: float
    data_completeness: float
    safety_clearance: float
    indication_text_corpus: str = ""


@dataclass
class CandidateEvaluation:
    """Complete evaluation outcome for a single suspension product."""

    product_id: int
    product_code: str
    generic_name: str
    brand_name: str
    api_name: str
    strength: str
    dosage_form: str
    route_of_administration: str
    therapeutic_class: str
    verification_status: str
    last_verification_date: Optional[date]
    evidence_reference: Optional[str]
    eligibility_status: EligibilityStatus
    rank_position: Optional[int]
    total_score: Optional[float]
    score_breakdown: Optional[Dict[str, object]]
    allergy_report: AllergyScreeningReport
    contraindication_report: ContraindicationScreeningReport
    interaction_report: InteractionScreeningReport
    explanation: CandidateExplanation


@dataclass
class RecommendationOutput:
    """Aggregate output returned after executing Steps 1–10."""

    patient_id: int
    patient_code: str
    indication_input: str
    algorithm_version: str
    weight_profile_version: str
    weights_clinically_validated: bool
    candidates_scanned: int
    indication_matched_count: int
    ranked_candidates: List[CandidateEvaluation] = field(default_factory=list)
    excluded_candidates: List[CandidateEvaluation] = field(default_factory=list)
    global_warnings: List[str] = field(default_factory=list)
    has_safety_alerts: bool = False
    has_demo_data: bool = False
    input_snapshot: Dict[str, object] = field(default_factory=dict)


class BaseRanker(ABC):
    """Strategy interface decoupling ranking algorithms from hard safety rules."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable strategy identifier."""

    @abstractmethod
    def score(
        self,
        features: CandidateFeatures,
        query_text: str,
    ) -> Tuple[float, Dict[str, object]]:
        """Return (total_score in [0, 1], component breakdown dictionary)."""


class DeterministicWeightedRanker(BaseRanker):
    """Explainable weighted linear ranker driven by configurable settings."""

    def __init__(self, weights: Mapping[str, float], clinically_validated: bool = False) -> None:
        self._weights = dict(weights)
        self._clinically_validated = clinically_validated

    @property
    def name(self) -> str:
        return "deterministic_weighted_v1"

    def score(
        self,
        features: CandidateFeatures,
        query_text: str,
    ) -> Tuple[float, Dict[str, object]]:
        raw_map = {
            "indication_match": features.indication_match,
            "verification_freshness": features.verification_freshness,
            "formulation_suitability": features.formulation_suitability,
            "data_completeness": features.data_completeness,
            "safety_clearance": features.safety_clearance,
        }
        total = 0.0
        components: Dict[str, Dict[str, float]] = {}
        for key, weight in self._weights.items():
            val = max(0.0, min(1.0, float(raw_map.get(key, 0.0))))
            contrib = round(weight * val, 6)
            total += weight * val
            components[key] = {
                "raw": round(val, 4),
                "weight": round(weight, 4),
                "contribution": round(contrib, 4),
            }

        clamped = round(max(0.0, min(1.0, total)), 4)
        breakdown: Dict[str, object] = {
            "strategy": self.name,
            "clinically_validated_weights": self._clinically_validated,
            "components": components,
            "total_score": clamped,
        }
        return clamped, breakdown


class TFIDFCosineSimilarityRanker(BaseRanker):
    """Optional content-based ranker hook using Scikit-learn TF-IDF cosine similarity.

    Disabled as primary production driver until evaluated against a
    clinician-labeled benchmark dataset showing improvement over deterministic rules.
    Never permitted to bypass Hard Safety Gates.
    """

    def __init__(self, base_ranker: DeterministicWeightedRanker, blend: float = 0.15) -> None:
        self._base = base_ranker
        self._blend = max(0.0, min(0.5, blend))

    @property
    def name(self) -> str:
        return "hybrid_tfidf_cosine_experimental"

    def score(
        self,
        features: CandidateFeatures,
        query_text: str,
    ) -> Tuple[float, Dict[str, object]]:
        base_score, breakdown = self._base.score(features, query_text)
        sim_score = 0.0
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.metrics.pairwise import cosine_similarity

            corpus = [normalize_text(query_text), normalize_text(features.indication_text_corpus)]
            if all(corpus):
                vec = TfidfVectorizer().fit_transform(corpus)
                sim_score = float(cosine_similarity(vec[0:1], vec[1:2])[0][0])
        except Exception:
            sim_score = 0.0

        combined = round((1.0 - self._blend) * base_score + self._blend * sim_score, 4)
        breakdown["strategy"] = self.name
        breakdown["tfidf_cosine_similarity"] = round(sim_score, 4)
        breakdown["tfidf_blend_weight"] = self._blend
        breakdown["total_score"] = combined
        return combined, breakdown


def _match_indication(
    query_norm: str,
    product: PharmaceuticalProduct,
) -> Optional[Tuple[float, str]]:
    """Return (match_quality, explanation_detail) if product matches requested indication."""
    q_tokens = {tok for tok in query_norm.split() if len(tok) >= 3}
    best: Optional[Tuple[float, str]] = None

    for ind in product.indications:
        ind_norm = ind.normalized_indication or normalize_text(ind.indication_text)
        if not ind_norm:
            continue
        if query_norm == ind_norm:
            return (1.0, f"Exact indication match ('{ind.indication_text}').")
        if query_norm in ind_norm or ind_norm in query_norm:
            cand = (0.85, f"Direct phrase indication match ('{ind.indication_text}').")
            if best is None or cand[0] > best[0]:
                best = cand
            continue
        i_tokens = {tok for tok in ind_norm.split() if len(tok) >= 3}
        overlap = q_tokens & i_tokens
        if overlap and len(overlap) / max(len(q_tokens), 1) >= 0.5:
            ratio = len(overlap) / max(len(q_tokens | i_tokens), 1)
            cand = (
                round(max(0.55, min(0.8, 0.5 + ratio * 0.3)), 2),
                f"Partial indication match ('{ind.indication_text}'; shared: {', '.join(sorted(overlap))}).",
            )
            if best is None or cand[0] > best[0]:
                best = cand

    return best


def _verification_freshness_score(product: PharmaceuticalProduct) -> float:
    if product.verification_status == VerificationStatus.VERIFIED.value:
        if product.last_verification_date is not None:
            age_days = (date.today() - product.last_verification_date).days
            if age_days <= 365:
                return 1.0
            if age_days <= 730:
                return 0.8
        return 0.7
    if product.verification_status == VerificationStatus.UNVERIFIED.value:
        return 0.4
    return 0.2  # demo


class RecommendationEngine:
    """Executes Steps 1–10 of the explainable recommendation pipeline."""

    def __init__(
        self,
        settings: Settings,
        safety_checker: SafetyChecker,
        contraindication_checker: ContraindicationChecker,
        interaction_checker: InteractionChecker,
        explanation_engine: ExplanationEngine,
        ranker: Optional[BaseRanker] = None,
    ) -> None:
        self._settings = settings
        self._safety = safety_checker
        self._contraindication = contraindication_checker
        self._interaction = interaction_checker
        self._explainer = explanation_engine
        self._ranker = ranker or DeterministicWeightedRanker(
            weights=settings.ranking_weights,
            clinically_validated=settings.weights_clinically_validated,
        )

    def run(
        self,
        request: RecommendationRequest,
        db_session,
    ) -> RecommendationOutput:
        """Execute Steps 1–10 inside the caller's SQLAlchemy session."""
        # Step 1 & Step 2: Validate request and load patient.
        missing: List[str] = []
        indication_norm = normalize_text(request.indication)
        if not indication_norm or len(indication_norm) < 3:
            missing.append("A verified clinical indication (minimum 3 characters) is required.")

        patient = db_session.scalar(
            select(Patient)
            .options(
                selectinload(Patient.allergies),
                selectinload(Patient.conditions),
                selectinload(Patient.medications),
            )
            .where(Patient.id == request.patient_id)
        )
        if patient is None:
            missing.append(f"Patient ID {request.patient_id} does not exist.")
        elif not patient.is_active:
            missing.append(f"Patient '{patient.patient_code}' is inactive.")
        else:
            if (
                request.require_known_allergy_status
                and patient.allergy_assessment_status == AllergyAssessmentStatus.UNKNOWN.value
            ):
                missing.append(
                    "Patient allergy assessment status is UNKNOWN. Document allergies or "
                    "explicitly confirm NONE_VERIFIED before running recommendations."
                )

        if missing:
            raise MissingClinicalInfoError(missing)

        assert patient is not None
        active_allergies = [a for a in patient.allergies if a.is_active]
        active_conditions = [c for c in patient.conditions if c.status == "active"]
        active_meds = [m for m in patient.medications if m.is_active]

        global_warnings: List[str] = []
        if not self._settings.weights_clinically_validated:
            global_warnings.append(
                f"Ranking uses unvalidated development baseline weights "
                f"({self._settings.weight_profile_version})."
            )
        if patient.allergy_assessment_status == AllergyAssessmentStatus.UNKNOWN.value:
            global_warnings.append(
                "Patient allergy assessment is UNKNOWN; all candidates require allergy review."
            )
        if patient.weight_kg is None:
            global_warnings.append(
                "Patient weight is not documented (verify clinical relevance prior to care)."
            )

        input_snapshot: Dict[str, object] = {
            "patient_code": patient.patient_code,
            "age_years": patient.age_years,
            "weight_kg": patient.weight_kg,
            "allergy_assessment_status": patient.allergy_assessment_status,
            "active_allergy_count": len(active_allergies),
            "active_condition_count": len(active_conditions),
            "active_medication_count": len(active_meds),
            "indication": request.indication.strip(),
            "formulation_constraints": {
                "dosage_form": request.formulation_constraints.dosage_form,
                "route_of_administration": request.formulation_constraints.route_of_administration,
                "avoid_excipients": list(request.formulation_constraints.avoid_excipients),
                "preferred_strength_substring": (
                    request.formulation_constraints.preferred_strength_substring
                ),
            },
        }

        # Step 3: Retrieve active candidate suspensions.
        stmt = (
            select(PharmaceuticalProduct)
            .options(
                selectinload(PharmaceuticalProduct.ingredients),
                selectinload(PharmaceuticalProduct.indications),
                selectinload(PharmaceuticalProduct.contraindications),
            )
            .where(PharmaceuticalProduct.product_status == "active")
        )
        if not request.include_demo_products:
            stmt = stmt.where(
                PharmaceuticalProduct.verification_status != VerificationStatus.DEMO.value
            )
        all_candidates = list(db_session.scalars(stmt).all())

        # Step 4: Hard eligibility filters (indication, dosage form, route).
        fc = request.formulation_constraints
        req_form_norm = normalize_text(fc.dosage_form)
        req_route_norm = normalize_text(fc.route_of_administration)
        avoid_exc_norms = {normalize_text(x) for x in fc.avoid_excipients if normalize_text(x)}
        pref_strength_norm = normalize_text(fc.preferred_strength_substring)

        evaluations: List[CandidateEvaluation] = []
        has_demo_data = False
        indication_matched_count = 0

        for product in all_candidates:
            ind_match = _match_indication(indication_norm, product)
            if ind_match is None:
                continue
            ind_score, ind_detail = ind_match

            if req_form_norm and req_form_norm not in normalize_text(product.dosage_form):
                continue
            if req_route_norm and req_route_norm != normalize_text(product.route_of_administration):
                continue

            indication_matched_count += 1
            if product.verification_status == VerificationStatus.DEMO.value:
                has_demo_data = True

            # Step 5: Allergy screening.
            allergy_rep = self._safety.evaluate_objects(
                patient=patient,
                active_allergies=active_allergies,
                product=product,
                ingredients=list(product.ingredients),
            )
            # Step 6: Contraindication screening.
            ci_rep = self._contraindication.evaluate(
                active_conditions=active_conditions,
                product_contraindications=list(product.contraindications),
            )
            # Step 7: Drug interaction screening.
            int_rep = self._interaction.evaluate_candidate_against_medications(
                candidate_api_name=product.api_name,
                active_medications=active_meds,
                db_session=db_session,
                patient_id=patient.id,
                product_id=product.id,
            )

            # Step 8: Pharmaceutical suitability & data completeness.
            criteria_ok: List[str] = [ind_detail]
            criteria_fail: List[str] = []
            safety_concerns: List[str] = []
            unavailable_data: List[str] = []
            refs: List[str] = []
            if product.reference_source:
                refs.append(product.reference_source)

            suitability_score = 1.0
            if req_form_norm:
                criteria_ok.append(f"Dosage form matches '{fc.dosage_form}'.")
            if req_route_norm:
                criteria_ok.append(f"Route matches '{fc.route_of_administration}'.")
            if pref_strength_norm:
                if pref_strength_norm in normalize_text(product.strength):
                    criteria_ok.append(f"Strength matches preference '{fc.preferred_strength_substring}'.")
                else:
                    criteria_fail.append(
                        f"Strength '{product.strength}' differs from preferred '{fc.preferred_strength_substring}'."
                    )
                    suitability_score -= 0.25

            # Check clinician-requested excipient avoidance.
            prod_exc_norms = {
                ing.normalized_name
                for ing in product.ingredients
                if ing.ingredient_role in (IngredientRole.EXCIPIENT.value, IngredientRole.ALLERGEN_TAG.value)
            }
            matched_avoided = sorted(avoid_exc_norms & prod_exc_norms)
            if matched_avoided:
                criteria_fail.append(
                    f"Contains excipient(s) requested to avoid: {', '.join(matched_avoided)}."
                )
                safety_concerns.append(
                    f"Formulation restriction conflict: contains {', '.join(matched_avoided)}."
                )
                suitability_score -= 0.5
            elif avoid_exc_norms and product.excipient_data_complete:
                criteria_ok.append("Does not list excipients requested to avoid.")

            if product.verification_status == VerificationStatus.DEMO.value:
                safety_concerns.append("DEMONSTRATION product record — not verified for clinical use.")
            elif product.verification_status == VerificationStatus.UNVERIFIED.value:
                safety_concerns.append("Product record is unverified and requires clinical confirmation.")

            # Collect screening findings.
            if allergy_rep.overall_outcome == AllergyOutcome.NO_DOCUMENTED_MATCH:
                criteria_ok.append("Allergy screening: no documented match.")
            else:
                for f in allergy_rep.findings:
                    if f.outcome == AllergyOutcome.INFORMATION_UNAVAILABLE:
                        unavailable_data.append(f.message)
                    else:
                        safety_concerns.append(f.message)

            if ci_rep.outcome == "NO_DOCUMENTED_CONTRAINDICATION":
                criteria_ok.append("Contraindication screening: no active condition match.")
            else:
                for cf in ci_rep.findings:
                    safety_concerns.append(
                        f"{cf.severity.value} contraindication: patient '{cf.patient_condition_name}' "
                        f"matches '{cf.product_contraindication_text}'."
                    )
                    refs.append(cf.reference_source)
            unavailable_data.extend(ci_rep.data_gaps)

            for int_f in int_rep.findings:
                if int_f.evidence_source:
                    refs.append(int_f.evidence_source)
                if int_f.outcome.value == "INTERACTION_FOUND":
                    safety_concerns.append(
                        f"Drug interaction ({int_f.severity_level}): {int_f.drug_a} + {int_f.drug_b} — {int_f.explanation}"
                    )
                elif int_f.outcome.value == "INTERACTION_DATA_INSUFFICIENT":
                    unavailable_data.append(
                        f"Interaction data insufficient for {int_f.drug_a} + {int_f.drug_b}."
                    )
            unavailable_data.extend(int_rep.notes)

            # HARD SAFETY GATE — non-overridable!
            if allergy_rep.is_hard_exclusion or ci_rep.is_hard_exclusion:
                eligibility = EligibilityStatus.EXCLUDED
            elif (
                allergy_rep.requires_review_flag
                or ci_rep.requires_review_flag
                or int_rep.has_interaction
                or bool(matched_avoided)
                or product.verification_status != VerificationStatus.VERIFIED.value
            ):
                eligibility = EligibilityStatus.FLAGGED
            else:
                eligibility = EligibilityStatus.ELIGIBLE

            # Step 9: Compute score ONLY for non-excluded candidates.
            if eligibility == EligibilityStatus.EXCLUDED:
                total_score: Optional[float] = None
                score_breakdown: Optional[Dict[str, object]] = None
            else:
                completeness = 0.0
                completeness += 0.4 if product.excipient_data_complete else 0.0
                completeness += 0.3 if product.contraindications else 0.0
                completeness += 0.3 if not int_rep.has_data_gaps else 0.0

                safety_clearance = 1.0
                if allergy_rep.overall_outcome == AllergyOutcome.POTENTIAL_INGREDIENT_MATCH:
                    safety_clearance = 0.2
                elif allergy_rep.overall_outcome == AllergyOutcome.INFORMATION_UNAVAILABLE:
                    safety_clearance = 0.5
                if ci_rep.requires_review_flag:
                    safety_clearance = min(safety_clearance, 0.25)
                if int_rep.has_high_severity_interaction:
                    safety_clearance = min(safety_clearance, 0.15)
                elif int_rep.has_interaction:
                    safety_clearance = min(safety_clearance, 0.4)

                corpus = " ".join(
                    [
                        product.therapeutic_class,
                        product.dosage_form,
                        " ".join(i.indication_text for i in product.indications),
                    ]
                )
                features = CandidateFeatures(
                    indication_match=ind_score,
                    verification_freshness=_verification_freshness_score(product),
                    formulation_suitability=max(0.0, suitability_score),
                    data_completeness=min(1.0, completeness),
                    safety_clearance=safety_clearance,
                    indication_text_corpus=corpus,
                )
                total_score, score_breakdown = self._ranker.score(
                    features, request.indication
                )

            # Step 10: Generate transparent clinician-facing explanation.
            explanation = self._explainer.build_explanation(
                product_code=product.product_code,
                generic_name=product.generic_name,
                brand_name=product.brand_name,
                indication_query=request.indication.strip(),
                indication_match_detail=ind_detail,
                eligibility_status=eligibility,
                criteria_satisfied=criteria_ok,
                criteria_not_satisfied=criteria_fail,
                safety_concerns=safety_concerns,
                unavailable_data=unavailable_data,
                evidence_references=refs,
                score_breakdown=score_breakdown,
                total_score=total_score,
                verification_status=product.verification_status,
            )

            evaluations.append(
                CandidateEvaluation(
                    product_id=product.id,
                    product_code=product.product_code,
                    generic_name=product.generic_name,
                    brand_name=product.brand_name,
                    api_name=product.api_name,
                    strength=product.strength,
                    dosage_form=product.dosage_form,
                    route_of_administration=product.route_of_administration,
                    therapeutic_class=product.therapeutic_class,
                    verification_status=product.verification_status,
                    last_verification_date=product.last_verification_date,
                    evidence_reference=product.reference_source,
                    eligibility_status=eligibility,
                    rank_position=None,
                    total_score=total_score,
                    score_breakdown=score_breakdown,
                    allergy_report=allergy_rep,
                    contraindication_report=ci_rep,
                    interaction_report=int_rep,
                    explanation=explanation,
                )
            )

        ranked = [e for e in evaluations if e.eligibility_status != EligibilityStatus.EXCLUDED]
        excluded = [e for e in evaluations if e.eligibility_status == EligibilityStatus.EXCLUDED]

        # ELIGIBLE always sorts ahead of FLAGGED; then descending score; then code.
        ranked.sort(
            key=lambda e: (
                0 if e.eligibility_status == EligibilityStatus.ELIGIBLE else 1,
                -(e.total_score or 0.0),
                e.product_code,
            )
        )
        for idx, item in enumerate(ranked, start=1):
            item.rank_position = idx

        has_safety_alerts = bool(excluded) or any(
            e.allergy_report.overall_outcome != AllergyOutcome.NO_DOCUMENTED_MATCH
            or e.contraindication_report.outcome != "NO_DOCUMENTED_CONTRAINDICATION"
            or e.interaction_report.has_interaction
            for e in ranked
        )

        if has_demo_data:
            global_warnings.append(
                "One or more evaluated candidates are DEMONSTRATION records — do not use for clinical care."
            )
        if indication_matched_count == 0:
            global_warnings.append(
                f"No active pharmaceutical suspension matched indication '{request.indication.strip()}' "
                "and the requested formulation filters."
            )

        return RecommendationOutput(
            patient_id=patient.id,
            patient_code=patient.patient_code,
            indication_input=request.indication.strip(),
            algorithm_version=self._settings.algorithm_version,
            weight_profile_version=self._settings.weight_profile_version,
            weights_clinically_validated=self._settings.weights_clinically_validated,
            candidates_scanned=len(all_candidates),
            indication_matched_count=indication_matched_count,
            ranked_candidates=ranked,
            excluded_candidates=excluded,
            global_warnings=global_warnings,
            has_safety_alerts=has_safety_alerts,
            has_demo_data=has_demo_data,
            input_snapshot=input_snapshot,
        )
