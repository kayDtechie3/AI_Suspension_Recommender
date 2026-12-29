"""Clinical Decision Support Workflow orchestrator (Module 7).

Connects Patient Management, Recommendation Engine, Safety Checkers, immutable
Clinical Reviews, and Audit Logging inside atomic database transactions.
Never auto-approves recommendations.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from sqlalchemy import desc, select
from sqlalchemy.orm import selectinload

from database.database_manager import DatabaseManager
from database.models import (
    ClinicalReview,
    RecommendationResult,
    RecommendationSession,
)
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext, has_permission
from modules.interaction_checker import InteractionChecker
from modules.recommendation_engine import (
    RecommendationEngine,
    RecommendationOutput,
    RecommendationRequest,
)
from modules.safety_checker import SafetyChecker
from utils.validators import AuditOutcome, EligibilityStatus, ReviewDecision

TERMINAL_DECISIONS = frozenset(
    {
        ReviewDecision.APPROVED.value,
        ReviewDecision.REJECTED.value,
    }
)


class WorkflowError(RuntimeError):
    """Raised on invalid review state transitions or unsafe selections."""


@dataclass
class SessionDetailDTO:
    """Complete session detail for Clinical Review and historical inspection."""

    session: RecommendationSession
    ranked_results: List[RecommendationResult] = field(default_factory=list)
    excluded_results: List[RecommendationResult] = field(default_factory=list)
    reviews: List[ClinicalReview] = field(default_factory=list)
    input_snapshot: Dict[str, object] = field(default_factory=dict)


class ClinicalWorkflow:
    """Orchestrates recommendation execution, persistence, and professional sign-off."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        auth_service: AuthenticationService,
        audit_logger: AuditLogger,
        recommendation_engine: RecommendationEngine,
        safety_checker: SafetyChecker,
        interaction_checker: InteractionChecker,
    ) -> None:
        self._db = db_manager
        self._auth = auth_service
        self._audit = audit_logger
        self._engine = recommendation_engine
        self._safety = safety_checker
        self._interaction = interaction_checker

    def run_recommendation_session(
        self,
        request: RecommendationRequest,
        actor: SessionContext,
    ) -> Tuple[int, str, RecommendationOutput]:
        """Execute 12-step recommendation pipeline and persist atomically."""
        perm = (
            "recommendation:execute"
            if has_permission(actor.role, "recommendation:execute")
            else "recommendation:prepare"
        )
        active_actor = self._auth.require_permission(
            actor, perm, entity_type="recommendation_sessions"
        )

        with self._db.session() as db_session:
            output = self._engine.run(request, db_session=db_session)
            session_code = f"REC-{uuid.uuid4().hex[:10].upper()}"

            rec_session = RecommendationSession(
                session_code=session_code,
                patient_id=output.patient_id,
                requested_by=active_actor.user_id,
                indication_input=output.indication_input,
                formulation_constraints_json=json.dumps(
                    output.input_snapshot.get("formulation_constraints", {})
                ),
                input_snapshot_json=json.dumps(output.input_snapshot, sort_keys=True),
                algorithm_version=output.algorithm_version,
                weight_profile_version=output.weight_profile_version,
                # NEVER auto-approve!
                overall_status=ReviewDecision.PENDING_REVIEW.value,
                has_safety_alerts=output.has_safety_alerts,
                has_demo_data=output.has_demo_data,
            )
            db_session.add(rec_session)
            db_session.flush()

            all_evals = output.ranked_candidates + output.excluded_candidates
            for ev in all_evals:
                db_session.add(
                    RecommendationResult(
                        session_id=rec_session.id,
                        product_id=ev.product_id,
                        eligibility_status=ev.eligibility_status.value,
                        rank_position=ev.rank_position,
                        total_score=ev.total_score,
                        score_breakdown_json=json.dumps(ev.score_breakdown or {}),
                        allergy_outcome=ev.allergy_report.overall_outcome.value,
                        interaction_summary_outcome=ev.interaction_report.summary_outcome.value,
                        contraindication_outcome=ev.contraindication_report.outcome,
                        explanation_json=json.dumps(ev.explanation.to_dict()),
                        evidence_reference=ev.evidence_reference,
                        verification_status_snapshot=ev.verification_status,
                    )
                )
                self._safety.persist_report(
                    report=ev.allergy_report,
                    checked_by_user_id=active_actor.user_id,
                    session_id=rec_session.id,
                    db_session=db_session,
                )
                self._interaction.persist_report(
                    report=ev.interaction_report,
                    checked_by_user_id=active_actor.user_id,
                    session_id=rec_session.id,
                    db_session=db_session,
                )

            self._audit.log(
                action_type="RECOMMENDATION_SESSION_CREATED",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="recommendation_sessions",
                entity_id=rec_session.id,
                metadata={
                    "session_code": rec_session.session_code,
                    "patient_id": output.patient_id,
                    "ranked_count": len(output.ranked_candidates),
                    "excluded_count": len(output.excluded_candidates),
                    "has_safety_alerts": output.has_safety_alerts,
                    "has_demo_data": output.has_demo_data,
                },
                session=db_session,
            )
            return rec_session.id, rec_session.session_code, output

    def submit_clinical_review(
        self,
        session_id: int,
        decision: ReviewDecision,
        rationale: str,
        actor: SessionContext,
        selected_product_id: Optional[int] = None,
    ) -> ClinicalReview:
        """Record an immutable professional clinical review decision."""
        active_actor = self._auth.require_permission(
            actor,
            "review:decide",
            entity_type="recommendation_sessions",
            entity_id=session_id,
        )
        if decision == ReviewDecision.PENDING_REVIEW:
            raise WorkflowError("Review decision cannot be set back to 'Pending review'.")
        cleaned_rationale = (rationale or "").strip()
        if len(cleaned_rationale) < 10:
            raise WorkflowError(
                "A documented clinical rationale (minimum 10 characters) is required."
            )

        with self._db.session() as db_session:
            rec_session = db_session.scalar(
                select(RecommendationSession)
                .options(selectinload(RecommendationSession.results))
                .where(RecommendationSession.id == session_id)
            )
            if rec_session is None:
                raise LookupError(f"Recommendation session ID {session_id} not found.")

            if rec_session.overall_status in TERMINAL_DECISIONS:
                raise WorkflowError(
                    f"Session '{rec_session.session_code}' is already finalized "
                    f"({rec_session.overall_status}) and cannot be overwritten."
                )

            if selected_product_id is not None:
                matched = next(
                    (r for r in rec_session.results if r.product_id == selected_product_id),
                    None,
                )
                if matched is None:
                    raise WorkflowError(
                        "Selected product does not belong to this recommendation session."
                    )
                if matched.eligibility_status == EligibilityStatus.EXCLUDED.value:
                    raise WorkflowError(
                        "Safety-excluded product cannot be selected as an approved recommendation."
                    )

            review = ClinicalReview(
                session_id=rec_session.id,
                reviewer_id=active_actor.user_id,
                decision=decision.value,
                rationale=cleaned_rationale,
                selected_product_id=selected_product_id,
            )
            db_session.add(review)
            rec_session.overall_status = decision.value
            db_session.flush()

            self._audit.log(
                action_type="CLINICAL_REVIEW_SUBMITTED",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="clinical_reviews",
                entity_id=review.id,
                metadata={
                    "session_id": rec_session.id,
                    "session_code": rec_session.session_code,
                    "decision": decision.value,
                    "selected_product_id": selected_product_id,
                },
                session=db_session,
            )
            return review

    def get_session_detail(
        self,
        session_id: int,
        actor: SessionContext,
    ) -> SessionDetailDTO:
        """Load full persisted session details including results and reviews."""
        self._auth.require_permission(
            actor,
            "review:read",
            entity_type="recommendation_sessions",
            entity_id=session_id,
        )
        with self._db.session() as db_session:
            rec_session = db_session.scalar(
                select(RecommendationSession)
                .options(
                    selectinload(RecommendationSession.results).selectinload(
                        RecommendationResult.product
                    ),
                    selectinload(RecommendationSession.clinical_reviews),
                )
                .where(RecommendationSession.id == session_id)
            )
            if rec_session is None:
                raise LookupError(f"Recommendation session ID {session_id} not found.")

            ranked = sorted(
                [
                    r
                    for r in rec_session.results
                    if r.eligibility_status != EligibilityStatus.EXCLUDED.value
                ],
                key=lambda r: (r.rank_position or 9999, r.id),
            )
            excluded = [
                r
                for r in rec_session.results
                if r.eligibility_status == EligibilityStatus.EXCLUDED.value
            ]
            reviews = sorted(rec_session.clinical_reviews, key=lambda rev: rev.reviewed_at)
            try:
                snapshot = json.loads(rec_session.input_snapshot_json or "{}")
            except json.JSONDecodeError:
                snapshot = {}

            return SessionDetailDTO(
                session=rec_session,
                ranked_results=ranked,
                excluded_results=excluded,
                reviews=reviews,
                input_snapshot=snapshot,
            )

    def list_sessions(
        self,
        actor: SessionContext,
        status_filter: Optional[str] = None,
        patient_id: Optional[int] = None,
        limit: int = 100,
    ) -> List[RecommendationSession]:
        """List recommendation sessions for Clinical Review queue and dashboards."""
        perm = (
            "review:read"
            if has_permission(actor.role, "review:read")
            else "recommendation:prepare"
        )
        self._auth.require_permission(actor, perm, entity_type="recommendation_sessions")
        capped = max(1, min(limit, 500))
        with self._db.session() as db_session:
            stmt = select(RecommendationSession)
            if status_filter:
                stmt = stmt.where(RecommendationSession.overall_status == status_filter)
            if patient_id is not None:
                stmt = stmt.where(RecommendationSession.patient_id == patient_id)
            stmt = stmt.order_by(desc(RecommendationSession.created_at)).limit(capped)
            return list(db_session.scalars(stmt).all())
