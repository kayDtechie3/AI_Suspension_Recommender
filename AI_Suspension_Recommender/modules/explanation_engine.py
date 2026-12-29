"""Explainability engine producing transparent clinical rationales (Module 8).

Generates structured, reproducible explanations for both eligible/flagged and
safety-excluded pharmaceutical suspension candidates without prescribing or
calculating unverified patient doses.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

from utils.validators import EligibilityStatus


@dataclass
class CandidateExplanation:
    """Structured explanation stored alongside every RecommendationResult."""

    why_considered: str
    criteria_satisfied: List[str] = field(default_factory=list)
    criteria_not_satisfied: List[str] = field(default_factory=list)
    safety_checks_performed: List[str] = field(default_factory=list)
    safety_concerns: List[str] = field(default_factory=list)
    unavailable_data: List[str] = field(default_factory=list)
    score_breakdown: Optional[Dict[str, object]] = None
    evidence_references: List[str] = field(default_factory=list)
    summary_text: str = ""
    clinical_boundary_note: str = (
        "Decision support only: no specific patient dose or administration "
        "schedule is generated. Requires qualified professional review."
    )

    def to_dict(self) -> Dict[str, object]:
        """Serialize explanation for immutable JSON storage."""
        return asdict(self)


class ExplanationEngine:
    """Transforms deterministic screening and scoring outputs into clear prose."""

    def build_explanation(
        self,
        product_code: str,
        generic_name: str,
        brand_name: str,
        indication_query: str,
        indication_match_detail: str,
        eligibility_status: EligibilityStatus,
        criteria_satisfied: List[str],
        criteria_not_satisfied: List[str],
        safety_concerns: List[str],
        unavailable_data: List[str],
        evidence_references: List[str],
        score_breakdown: Optional[Dict[str, object]],
        total_score: Optional[float],
        verification_status: str,
    ) -> CandidateExplanation:
        """Assemble a transparent clinician-facing explanation."""
        why_considered = (
            f"{generic_name} ({brand_name}, code {product_code}) was evaluated for "
            f"indication '{indication_query}': {indication_match_detail}"
        )
        checks_performed = [
            "Approved indication and active status eligibility filter",
            "Allergy and excipient screening (4-state taxonomy)",
            "Active condition contraindication screening",
            "Active medication drug interaction database lookup",
            "Formulation suitability and verification status check",
        ]

        if eligibility_status == EligibilityStatus.EXCLUDED:
            summary = (
                f"EXCLUDED by Hard Safety Gate. Not ranked or promoted regardless of "
                f"suitability criteria. Concerns: {'; '.join(safety_concerns) or 'Safety rule triggered.'}"
            )
        elif eligibility_status == EligibilityStatus.FLAGGED:
            score_txt = f"{total_score:.3f}" if total_score is not None else "N/A"
            concern_count = len(safety_concerns) + len(unavailable_data)
            summary = (
                f"FLAGGED for mandatory professional review (dev-weighted score: {score_txt}). "
                f"{concern_count} safety warning(s) or data gap(s) require clinical verification."
            )
        else:
            score_txt = f"{total_score:.3f}" if total_score is not None else "N/A"
            summary = (
                f"ELIGIBLE for professional review (dev-weighted score: {score_txt}). "
                f"No hard safety exclusions triggered. Record status: {verification_status.upper()}."
            )

        deduped_refs = list(dict.fromkeys(r for r in evidence_references if r))
        if not deduped_refs:
            deduped_refs = ["No reference source recorded"]

        return CandidateExplanation(
            why_considered=why_considered,
            criteria_satisfied=list(criteria_satisfied),
            criteria_not_satisfied=list(criteria_not_satisfied),
            safety_checks_performed=checks_performed,
            safety_concerns=list(safety_concerns),
            unavailable_data=list(unavailable_data),
            score_breakdown=score_breakdown,
            evidence_references=deduped_refs,
            summary_text=summary,
        )
