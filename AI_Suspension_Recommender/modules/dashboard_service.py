"""Live database-backed analytics service for the Dashboard (Module 1).

All KPIs and chart datasets are computed dynamically from real SQLAlchemy
records—never hardcoded placeholder values.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List

from sqlalchemy import desc, func, select

from database.database_manager import DatabaseManager
from database.models import (
    AllergyScreeningResult,
    AuditLog,
    ClinicalReview,
    Patient,
    PharmaceuticalProduct,
    RecommendationSession,
)
from utils.validators import ReviewDecision, VerificationStatus


@dataclass
class DashboardSnapshot:
    """Real-time KPI metrics and chart datasets for Module 1."""

    total_patients: int
    total_products: int
    active_products: int
    demo_products: int
    total_sessions: int
    completed_reviews: int
    pending_reviews: int
    safety_alert_sessions: int
    category_distribution: List[Dict[str, object]] = field(default_factory=list)
    review_status_distribution: List[Dict[str, object]] = field(default_factory=list)
    patient_registration_trend: List[Dict[str, object]] = field(default_factory=list)
    allergy_outcome_distribution: List[Dict[str, object]] = field(default_factory=list)
    recent_activities: List[Dict[str, object]] = field(default_factory=list)


class DashboardService:
    """Computes live KPI metrics and chart series from database tables."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager

    def build_snapshot(self, recent_activity_limit: int = 15) -> DashboardSnapshot:
        """Query live database counts and distributions for Dashboard rendering."""
        with self._db.session() as db_session:
            total_patients = int(
                db_session.scalar(
                    select(func.count(Patient.id)).where(Patient.is_active.is_(True))
                )
                or 0
            )
            total_products = int(
                db_session.scalar(select(func.count(PharmaceuticalProduct.id))) or 0
            )
            active_products = int(
                db_session.scalar(
                    select(func.count(PharmaceuticalProduct.id)).where(
                        PharmaceuticalProduct.product_status == "active"
                    )
                )
                or 0
            )
            demo_products = int(
                db_session.scalar(
                    select(func.count(PharmaceuticalProduct.id)).where(
                        PharmaceuticalProduct.verification_status == VerificationStatus.DEMO.value
                    )
                )
                or 0
            )
            total_sessions = int(
                db_session.scalar(select(func.count(RecommendationSession.id))) or 0
            )
            completed_reviews = int(
                db_session.scalar(
                    select(func.count(RecommendationSession.id)).where(
                        RecommendationSession.overall_status.in_(
                            [
                                ReviewDecision.APPROVED.value,
                                ReviewDecision.REJECTED.value,
                            ]
                        )
                    )
                )
                or 0
            )
            pending_reviews = int(
                db_session.scalar(
                    select(func.count(RecommendationSession.id)).where(
                        RecommendationSession.overall_status.in_(
                            [
                                ReviewDecision.PENDING_REVIEW.value,
                                ReviewDecision.REQUIRES_MORE_INFO.value,
                            ]
                        )
                    )
                )
                or 0
            )
            safety_alert_sessions = int(
                db_session.scalar(
                    select(func.count(RecommendationSession.id)).where(
                        RecommendationSession.has_safety_alerts.is_(True)
                    )
                )
                or 0
            )

            # Product category distribution.
            cat_rows = db_session.execute(
                select(
                    PharmaceuticalProduct.pharmaceutical_category,
                    func.count(PharmaceuticalProduct.id),
                ).group_by(PharmaceuticalProduct.pharmaceutical_category)
            ).all()
            category_distribution = [
                {"category": cat or "Uncategorized", "count": int(cnt)}
                for cat, cnt in cat_rows
            ]

            # Recommendation status distribution.
            status_rows = db_session.execute(
                select(
                    RecommendationSession.overall_status,
                    func.count(RecommendationSession.id),
                ).group_by(RecommendationSession.overall_status)
            ).all()
            review_status_distribution = [
                {"status": st, "count": int(cnt)} for st, cnt in status_rows
            ]

            # Patient registration trend grouped by ISO date.
            pat_dates = db_session.scalars(
                select(Patient.created_at).order_by(Patient.created_at)
            ).all()
            date_counts = Counter(
                dt.strftime("%Y-%m-%d") for dt in pat_dates if dt is not None
            )
            patient_registration_trend = [
                {"date": d, "count": c} for d, c in sorted(date_counts.items())
            ]

            # Allergy screening outcome distribution.
            alg_rows = db_session.execute(
                select(
                    AllergyScreeningResult.outcome,
                    func.count(AllergyScreeningResult.id),
                ).group_by(AllergyScreeningResult.outcome)
            ).all()
            allergy_outcome_distribution = [
                {"outcome": out, "count": int(cnt)} for out, cnt in alg_rows
            ]

            # Recent PHI-free activity feed.
            audit_rows = db_session.scalars(
                select(AuditLog)
                .order_by(desc(AuditLog.occurred_at), desc(AuditLog.id))
                .limit(max(1, min(recent_activity_limit, 50)))
            ).all()
            recent_activities = [
                {
                    "occurred_at": a.occurred_at.strftime("%Y-%m-%d %H:%M UTC")
                    if a.occurred_at
                    else "",
                    "actor_role": a.actor_role or "SYSTEM",
                    "action_type": a.action_type,
                    "entity_type": a.entity_type or "—",
                    "outcome": a.outcome,
                }
                for a in audit_rows
            ]

        return DashboardSnapshot(
            total_patients=total_patients,
            total_products=total_products,
            active_products=active_products,
            demo_products=demo_products,
            total_sessions=total_sessions,
            completed_reviews=completed_reviews,
            pending_reviews=pending_reviews,
            safety_alert_sessions=safety_alert_sessions,
            category_distribution=category_distribution,
            review_status_distribution=review_status_distribution,
            patient_registration_trend=patient_registration_trend,
            allergy_outcome_distribution=allergy_outcome_distribution,
            recent_activities=recent_activities,
        )
