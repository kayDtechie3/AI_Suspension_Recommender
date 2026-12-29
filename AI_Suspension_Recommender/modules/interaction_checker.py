"""Drug interaction screening engine (Module 6).

Compares medications strictly against configured database records. Never
invents interaction claims and explicitly reports INTERACTION_DATA_INSUFFICIENT
whenever a medication pair is absent from the interaction database.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select

from database.database_manager import DatabaseManager
from database.models import (
    DrugInteraction,
    InteractionScreeningResult,
    PatientMedication,
)
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext
from utils.security import canonical_drug_pair, normalize_text
from utils.validators import AuditOutcome, InteractionOutcome

_NO_INTERACTION_MARKERS = frozenset({"none", "no interaction", "no known interaction"})


def _split_api_components(raw_api: str) -> List[str]:
    """Split combination APIs like 'Magnesium Hydroxide / Aluminium Hydroxide'."""
    if not raw_api:
        return []
    parts = [normalize_text(p) for p in raw_api.split("/")]
    return [p for p in parts if p]


@dataclass
class InteractionPairFinding:
    """Screening outcome for a single drug pair."""

    drug_a: str
    drug_b: str
    outcome: InteractionOutcome
    severity_level: str
    explanation: str
    evidence_source: Optional[str] = None
    verification_status: Optional[str] = None
    interaction_id: Optional[int] = None
    mechanism: Optional[str] = None
    management_note: Optional[str] = None


@dataclass
class InteractionScreeningReport:
    """Aggregated drug interaction screening report."""

    patient_id: Optional[int]
    product_id: Optional[int]
    summary_outcome: InteractionOutcome
    findings: List[InteractionPairFinding] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def has_interaction(self) -> bool:
        return any(f.outcome == InteractionOutcome.INTERACTION_FOUND for f in self.findings)

    @property
    def has_data_gaps(self) -> bool:
        return any(
            f.outcome == InteractionOutcome.INTERACTION_DATA_INSUFFICIENT
            for f in self.findings
        )

    @property
    def has_high_severity_interaction(self) -> bool:
        for f in self.findings:
            if f.outcome != InteractionOutcome.INTERACTION_FOUND:
                continue
            sev = f.severity_level.lower()
            if any(token in sev for token in ("major", "severe", "contraindicated", "high")):
                return True
        return False


class InteractionChecker:
    """Checks drug-drug pairs against the configured drug_interactions table."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        auth_service: AuthenticationService,
        audit_logger: AuditLogger,
    ) -> None:
        self._db = db_manager
        self._auth = auth_service
        self._audit = audit_logger

    def _load_interaction_map(self, db_session) -> Dict[Tuple[str, str], DrugInteraction]:
        rows = db_session.scalars(select(DrugInteraction)).all()
        return {(r.drug_a_normalized, r.drug_b_normalized): r for r in rows}

    def _evaluate_pair(
        self,
        drug_a: str,
        drug_b: str,
        interaction_map: Dict[Tuple[str, str], DrugInteraction],
    ) -> Optional[InteractionPairFinding]:
        norm_a = normalize_text(drug_a)
        norm_b = normalize_text(drug_b)
        if not norm_a or not norm_b or norm_a == norm_b:
            return None

        key = canonical_drug_pair(norm_a, norm_b)
        record = interaction_map.get(key)
        if record is None:
            return InteractionPairFinding(
                drug_a=key[0],
                drug_b=key[1],
                outcome=InteractionOutcome.INTERACTION_DATA_INSUFFICIENT,
                severity_level="UNKNOWN",
                explanation=(
                    "No entry for this medication pair exists in the configured interaction "
                    "database. Absence of a record does NOT establish safety; verify with "
                    "a licensed clinical drug interaction reference."
                ),
                evidence_source="Configured database coverage gap",
                verification_status=None,
            )

        if record.severity_level.strip().lower() in _NO_INTERACTION_MARKERS:
            return InteractionPairFinding(
                drug_a=key[0],
                drug_b=key[1],
                outcome=InteractionOutcome.NO_RECORDED_INTERACTION_DB_CHECKED,
                severity_level=record.severity_level,
                explanation=record.clinical_effect,
                evidence_source=record.evidence_source,
                verification_status=record.verification_status,
                interaction_id=record.id,
            )

        return InteractionPairFinding(
            drug_a=key[0],
            drug_b=key[1],
            outcome=InteractionOutcome.INTERACTION_FOUND,
            severity_level=record.severity_level,
            explanation=record.clinical_effect,
            evidence_source=record.evidence_source,
            verification_status=record.verification_status,
            interaction_id=record.id,
            mechanism=record.mechanism,
            management_note=record.management_note,
        )

    @staticmethod
    def _summarize(findings: Sequence[InteractionPairFinding]) -> InteractionOutcome:
        if any(f.outcome == InteractionOutcome.INTERACTION_FOUND for f in findings):
            return InteractionOutcome.INTERACTION_FOUND
        if any(
            f.outcome == InteractionOutcome.INTERACTION_DATA_INSUFFICIENT
            for f in findings
        ):
            return InteractionOutcome.INTERACTION_DATA_INSUFFICIENT
        if findings:
            return InteractionOutcome.NO_RECORDED_INTERACTION_DB_CHECKED
        return InteractionOutcome.INTERACTION_DATA_INSUFFICIENT

    def evaluate_candidate_against_medications(
        self,
        candidate_api_name: str,
        active_medications: Sequence[PatientMedication],
        db_session,
        patient_id: Optional[int] = None,
        product_id: Optional[int] = None,
    ) -> InteractionScreeningReport:
        """Screen a candidate product API against a patient's active medications."""
        api_components = _split_api_components(candidate_api_name)
        interaction_map = self._load_interaction_map(db_session)
        findings: List[InteractionPairFinding] = []
        notes: List[str] = []

        if not interaction_map:
            notes.append(
                "Interaction database is currently empty; all checks report insufficient data."
            )

        med_names = [
            m.normalized_generic or normalize_text(m.generic_name)
            for m in active_medications
            if m.is_active
        ]
        if not med_names:
            notes.append(
                "No active current medications documented for this patient. Confirm "
                "prescription, OTC, and herbal medication history clinically."
            )
            return InteractionScreeningReport(
                patient_id=patient_id,
                product_id=product_id,
                summary_outcome=InteractionOutcome.INTERACTION_DATA_INSUFFICIENT,
                findings=[],
                notes=notes,
            )

        seen_pairs = set()
        for api_part in api_components:
            for med_norm in med_names:
                if not med_norm or api_part == med_norm:
                    continue
                pair = canonical_drug_pair(api_part, med_norm)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                finding = self._evaluate_pair(api_part, med_norm, interaction_map)
                if finding is not None:
                    findings.append(finding)

        return InteractionScreeningReport(
            patient_id=patient_id,
            product_id=product_id,
            summary_outcome=self._summarize(findings),
            findings=findings,
            notes=notes,
        )

    def persist_report(
        self,
        report: InteractionScreeningReport,
        checked_by_user_id: int,
        session_id: Optional[int] = None,
        db_session=None,
    ) -> List[InteractionScreeningResult]:
        """Persist interaction pair screening outcomes."""
        rows: List[InteractionScreeningResult] = []
        for finding in report.findings:
            rows.append(
                InteractionScreeningResult(
                    session_id=session_id,
                    patient_id=report.patient_id,
                    product_id=report.product_id,
                    drug_a=finding.drug_a,
                    drug_b=finding.drug_b,
                    interaction_id=finding.interaction_id,
                    severity_level=finding.severity_level,
                    outcome=finding.outcome.value,
                    explanation=finding.explanation,
                    evidence_source=finding.evidence_source,
                    checked_by=checked_by_user_id,
                )
            )
        if not rows:
            return []
        if db_session is not None:
            db_session.add_all(rows)
            db_session.flush()
            return rows
        with self._db.session() as local_session:
            local_session.add_all(rows)
            local_session.flush()
            return rows

    def check_medication_list(
        self,
        medications: Sequence[str],
        actor: SessionContext,
        patient_id: Optional[int] = None,
        persist: bool = True,
    ) -> InteractionScreeningReport:
        """Standalone authenticated pairwise check across a medication list."""
        active_actor = self._auth.require_permission(
            actor, "safety:execute", entity_type="interaction_screening_results"
        )
        normalized = sorted({normalize_text(m) for m in medications if normalize_text(m)})
        if len(normalized) < 2:
            raise ValueError("Provide at least 2 distinct medications to check interactions.")

        with self._db.session() as db_session:
            interaction_map = self._load_interaction_map(db_session)
            findings: List[InteractionPairFinding] = []
            for i in range(len(normalized)):
                for j in range(i + 1, len(normalized)):
                    finding = self._evaluate_pair(
                        normalized[i], normalized[j], interaction_map
                    )
                    if finding is not None:
                        findings.append(finding)

            report = InteractionScreeningReport(
                patient_id=patient_id,
                product_id=None,
                summary_outcome=self._summarize(findings),
                findings=findings,
                notes=(
                    ["Interaction database is empty; results reflect coverage gaps."]
                    if not interaction_map
                    else []
                ),
            )
            if persist:
                self.persist_report(
                    report=report,
                    checked_by_user_id=active_actor.user_id,
                    session_id=None,
                    db_session=db_session,
                )
            self._audit.log(
                action_type="SAFETY_INTERACTION_CHECK",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="interaction_screening_results",
                metadata={
                    "patient_id": patient_id,
                    "medication_count": len(normalized),
                    "pair_count": len(findings),
                    "summary_outcome": report.summary_outcome.value,
                },
                session=db_session,
            )
            return report
