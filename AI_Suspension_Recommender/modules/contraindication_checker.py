"""Contraindication screening module comparing active patient conditions to products."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Sequence

from database.models import Contraindication, PatientCondition
from utils.security import normalize_text
from utils.validators import ContraindicationSeverity

_STOP_WORDS = frozenset({"of", "and", "or", "with", "without", "the", "in", "to"})


def _significant_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in normalize_text(text).split()
        if len(tok) >= 4 and tok not in _STOP_WORDS
    }


@dataclass
class ContraindicationFinding:
    """Single contraindication match between a patient condition and product rule."""

    patient_condition_name: str
    product_contraindication_text: str
    severity: ContraindicationSeverity
    explanation: str
    reference_source: str


@dataclass
class ContraindicationScreeningReport:
    """Summary contraindication screening outcome for one patient-product pair."""

    outcome: str  # ABSOLUTE_CONTRAINDICATION | RELATIVE_CONTRAINDICATION | NO_DOCUMENTED_CONTRAINDICATION
    findings: List[ContraindicationFinding] = field(default_factory=list)
    data_gaps: List[str] = field(default_factory=list)

    @property
    def is_hard_exclusion(self) -> bool:
        return self.outcome == "ABSOLUTE_CONTRAINDICATION"

    @property
    def requires_review_flag(self) -> bool:
        return self.outcome == "RELATIVE_CONTRAINDICATION"


class ContraindicationChecker:
    """Evaluates active patient conditions against product contraindication records."""

    def evaluate(
        self,
        active_conditions: Sequence[PatientCondition],
        product_contraindications: Sequence[Contraindication],
    ) -> ContraindicationScreeningReport:
        """Screen active patient conditions against configured contraindications."""
        findings: List[ContraindicationFinding] = []
        data_gaps: List[str] = []

        live_conditions = [c for c in active_conditions if c.status == "active"]
        if not live_conditions:
            data_gaps.append(
                "No active medical conditions documented; verify relevant history clinically."
            )
        if not product_contraindications:
            data_gaps.append(
                "No structured contraindication rules recorded for this product."
            )

        for cond in live_conditions:
            c_norm = cond.normalized_condition or normalize_text(cond.condition_name)
            c_tokens = _significant_tokens(c_norm)
            for ci in product_contraindications:
                ci_norm = ci.normalized_condition or normalize_text(ci.condition_text)
                ci_tokens = _significant_tokens(ci_norm)
                exact_or_phrase = (
                    c_norm == ci_norm
                    or (len(ci_norm) >= 6 and ci_norm in c_norm)
                    or (len(c_norm) >= 6 and c_norm in ci_norm)
                )
                # Require at least 2 shared significant tokens for non-exact overlap
                # to reduce spurious single-word false matches.
                token_match = len(c_tokens & ci_tokens) >= 2
                if exact_or_phrase or token_match:
                    sev = ContraindicationSeverity(ci.severity)
                    findings.append(
                        ContraindicationFinding(
                            patient_condition_name=cond.condition_name,
                            product_contraindication_text=ci.condition_text,
                            severity=sev,
                            explanation=ci.explanation
                            or f"Documented condition matches {sev.value.lower()} contraindication.",
                            reference_source=ci.reference_source
                            or "Unspecified reference source",
                        )
                    )

        if any(f.severity == ContraindicationSeverity.ABSOLUTE for f in findings):
            outcome = "ABSOLUTE_CONTRAINDICATION"
        elif any(f.severity == ContraindicationSeverity.RELATIVE for f in findings):
            outcome = "RELATIVE_CONTRAINDICATION"
        else:
            outcome = "NO_DOCUMENTED_CONTRAINDICATION"

        return ContraindicationScreeningReport(
            outcome=outcome,
            findings=findings,
            data_gaps=data_gaps,
        )
