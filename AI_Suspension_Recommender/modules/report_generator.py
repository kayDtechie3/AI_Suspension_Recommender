"""Reporting and secure CSV/PDF export service for all 7 required reports (Module 9)."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import desc, select

from config.settings import CLINICAL_DISCLAIMER
from database.database_manager import DatabaseManager
from database.models import (
    AllergyScreeningResult,
    AuditLog,
    ClinicalReview,
    InteractionScreeningResult,
    Patient,
    PharmaceuticalProduct,
    RecommendationSession,
    utc_now,
)
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext, has_permission
from utils.helpers import escape_csv_formula
from utils.security import FieldEncryptor, mask_identifier
from utils.validators import AuditOutcome

REPORT_TITLES: Dict[str, str] = {
    "patient_registration": "Patient Registration Report (Minimized)",
    "pharmaceutical_product": "Pharmaceutical Suspension Product Report",
    "recommendation_history": "Recommendation Session History Report",
    "safety_screening": "Allergy & Safety Screening Report",
    "drug_interaction": "Drug Interaction Screening Report",
    "clinical_review": "Clinical Review Outcome Report",
    "system_activity": "System Activity & Audit Report",
}

REPORT_PERMISSION_ALTERNATIVES: Dict[str, Tuple[str, ...]] = {
    "patient_registration": ("report:read_clinical",),
    "pharmaceutical_product": ("product:read",),
    "recommendation_history": ("report:read_clinical", "report:read_compliance"),
    "safety_screening": ("report:read_clinical", "report:read_compliance"),
    "drug_interaction": ("report:read_clinical", "report:read_compliance"),
    "clinical_review": ("review:read",),
    "system_activity": ("report:read_system", "report:read_compliance", "audit:read_all"),
}


@dataclass
class GeneratedReport:
    """Tabular report payload ready for Streamlit display, CSV, or PDF export."""

    report_key: str
    title: str
    generated_at: datetime
    requested_by: str
    columns: List[str]
    rows: List[Dict[str, Any]]
    classification_note: str


class ReportGenerator:
    """Generates all 7 governed healthcare reports with RBAC and data minimization."""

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

    def _authorize_report(self, actor: SessionContext, report_key: str) -> SessionContext:
        if report_key not in REPORT_TITLES:
            raise ValueError(f"Unknown report type '{report_key}'.")
        candidates = REPORT_PERMISSION_ALTERNATIVES[report_key]
        for perm in candidates:
            if has_permission(actor.role, perm):
                return self._auth.require_permission(
                    actor, perm, entity_type="reports", entity_id=report_key
                )
        # Trigger standard audited AuthorizationError using the primary permission.
        return self._auth.require_permission(
            actor, candidates[0], entity_type="reports", entity_id=report_key
        )

    def _apply_date_bounds(self, stmt, col, start_dt: Optional[datetime], end_dt: Optional[datetime]):
        if start_dt is not None:
            stmt = stmt.where(col >= start_dt)
        if end_dt is not None:
            stmt = stmt.where(col <= end_dt)
        return stmt

    def generate(
        self,
        report_key: str,
        actor: SessionContext,
        start_dt: Optional[datetime] = None,
        end_dt: Optional[datetime] = None,
        limit: int = 500,
    ) -> GeneratedReport:
        """Build a minimized, role-authorized report from live database records."""
        active_actor = self._authorize_report(actor, report_key)
        capped = max(1, min(limit, 5000))
        builders: Dict[str, Callable[[Any], Tuple[List[str], List[Dict[str, Any]]]]] = {
            "patient_registration": lambda s: self._build_patient_report(s, start_dt, end_dt, capped),
            "pharmaceutical_product": lambda s: self._build_product_report(s, capped),
            "recommendation_history": lambda s: self._build_rec_report(s, start_dt, end_dt, capped),
            "safety_screening": lambda s: self._build_safety_report(s, start_dt, end_dt, capped),
            "drug_interaction": lambda s: self._build_interaction_report(s, start_dt, end_dt, capped),
            "clinical_review": lambda s: self._build_review_report(s, start_dt, end_dt, capped),
            "system_activity": lambda s: self._build_activity_report(s, start_dt, end_dt, capped),
        }

        with self._db.session() as db_session:
            columns, rows = builders[report_key](db_session)
            self._audit.log(
                action_type="REPORT_GENERATED",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="reports",
                entity_id=report_key,
                metadata={"row_count": len(rows)},
                session=db_session,
            )

        return GeneratedReport(
            report_key=report_key,
            title=REPORT_TITLES[report_key],
            generated_at=utc_now(),
            requested_by=f"{active_actor.username} ({active_actor.role.value})",
            columns=columns,
            rows=rows,
            classification_note="RESTRICTED — DATA MINIMIZED FOR PROFESSIONAL USE",
        )

    def _build_patient_report(self, db_session, start_dt, end_dt, limit: int):
        cols = [
            "patient_code",
            "masked_identifier",
            "age_years",
            "sex",
            "weight_kg",
            "allergy_assessment_status",
            "consent_recorded",
            "created_at",
        ]
        stmt = select(Patient).order_by(desc(Patient.created_at)).limit(limit)
        stmt = self._apply_date_bounds(stmt, Patient.created_at, start_dt, end_dt)
        rows = []
        for p in db_session.scalars(stmt).all():
            dec_name = self._encryptor.decrypt(p.display_name_enc) or ""
            rows.append(
                {
                    "patient_code": p.patient_code,
                    "masked_identifier": mask_identifier(dec_name),
                    "age_years": p.age_years,
                    "sex": p.sex or "—",
                    "weight_kg": p.weight_kg,
                    "allergy_assessment_status": p.allergy_assessment_status,
                    "consent_recorded": p.consent_recorded,
                    "created_at": p.created_at.isoformat() if p.created_at else "",
                }
            )
        return cols, rows

    def _build_product_report(self, db_session, limit: int):
        cols = [
            "product_code",
            "generic_name",
            "brand_name",
            "api_name",
            "therapeutic_class",
            "pharmaceutical_category",
            "strength",
            "dosage_form",
            "route_of_administration",
            "verification_status",
            "excipient_data_complete",
            "product_status",
        ]
        stmt = select(PharmaceuticalProduct).order_by(PharmaceuticalProduct.generic_name).limit(limit)
        rows = [
            {c: getattr(prod, c) for c in cols}
            for prod in db_session.scalars(stmt).all()
        ]
        return cols, rows

    def _build_rec_report(self, db_session, start_dt, end_dt, limit: int):
        cols = [
            "session_code",
            "patient_id",
            "indication_input",
            "overall_status",
            "has_safety_alerts",
            "has_demo_data",
            "algorithm_version",
            "created_at",
        ]
        stmt = select(RecommendationSession).order_by(desc(RecommendationSession.created_at)).limit(limit)
        stmt = self._apply_date_bounds(stmt, RecommendationSession.created_at, start_dt, end_dt)
        rows = []
        for s in db_session.scalars(stmt).all():
            rows.append(
                {
                    "session_code": s.session_code,
                    "patient_id": s.patient_id,
                    "indication_input": s.indication_input,
                    "overall_status": s.overall_status,
                    "has_safety_alerts": s.has_safety_alerts,
                    "has_demo_data": s.has_demo_data,
                    "algorithm_version": s.algorithm_version,
                    "created_at": s.created_at.isoformat() if s.created_at else "",
                }
            )
        return cols, rows

    def _build_safety_report(self, db_session, start_dt, end_dt, limit: int):
        cols = ["session_id", "patient_id", "product_id", "match_type", "outcome", "created_at"]
        stmt = select(AllergyScreeningResult).order_by(desc(AllergyScreeningResult.created_at)).limit(limit)
        stmt = self._apply_date_bounds(stmt, AllergyScreeningResult.created_at, start_dt, end_dt)
        rows = [
            {
                "session_id": r.session_id,
                "patient_id": r.patient_id,
                "product_id": r.product_id,
                "match_type": r.match_type,
                "outcome": r.outcome,
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in db_session.scalars(stmt).all()
        ]
        return cols, rows

    def _build_interaction_report(self, db_session, start_dt, end_dt, limit: int):
        cols = [
            "session_id",
            "drug_a",
            "drug_b",
            "severity_level",
            "outcome",
            "evidence_source",
            "created_at",
        ]
        stmt = select(InteractionScreeningResult).order_by(desc(InteractionScreeningResult.created_at)).limit(limit)
        stmt = self._apply_date_bounds(stmt, InteractionScreeningResult.created_at, start_dt, end_dt)
        rows = [
            {
                "session_id": r.session_id,
                "drug_a": r.drug_a,
                "drug_b": r.drug_b,
                "severity_level": r.severity_level,
                "outcome": r.outcome,
                "evidence_source": r.evidence_source or "",
                "created_at": r.created_at.isoformat() if r.created_at else "",
            }
            for r in db_session.scalars(stmt).all()
        ]
        return cols, rows

    def _build_review_report(self, db_session, start_dt, end_dt, limit: int):
        cols = ["session_id", "reviewer_id", "decision", "selected_product_id", "rationale_preview", "reviewed_at"]
        stmt = select(ClinicalReview).order_by(desc(ClinicalReview.reviewed_at)).limit(limit)
        stmt = self._apply_date_bounds(stmt, ClinicalReview.reviewed_at, start_dt, end_dt)
        rows = [
            {
                "session_id": r.session_id,
                "reviewer_id": r.reviewer_id,
                "decision": r.decision,
                "selected_product_id": r.selected_product_id,
                "rationale_preview": (r.rationale or "")[:140],
                "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else "",
            }
            for r in db_session.scalars(stmt).all()
        ]
        return cols, rows

    def _build_activity_report(self, db_session, start_dt, end_dt, limit: int):
        cols = ["event_uuid", "actor_user_id", "actor_role", "action_type", "entity_type", "entity_id", "outcome", "occurred_at"]
        stmt = select(AuditLog).order_by(desc(AuditLog.occurred_at)).limit(limit)
        stmt = self._apply_date_bounds(stmt, AuditLog.occurred_at, start_dt, end_dt)
        rows = [
            {
                "event_uuid": a.event_uuid,
                "actor_user_id": a.actor_user_id,
                "actor_role": a.actor_role or "",
                "action_type": a.action_type,
                "entity_type": a.entity_type or "",
                "entity_id": a.entity_id or "",
                "outcome": a.outcome,
                "occurred_at": a.occurred_at.isoformat() if a.occurred_at else "",
            }
            for a in db_session.scalars(stmt).all()
        ]
        return cols, rows

    def export_csv_bytes(self, report: GeneratedReport, actor: SessionContext) -> bytes:
        """Export report as UTF-8 CSV bytes with formula-injection protection."""
        active_actor = self._authorize_report(actor, report.report_key)
        buffer = io.StringIO()
        buffer.write(f"# {report.title}\n")
        buffer.write(f"# Generated UTC: {report.generated_at.isoformat()}\n")
        buffer.write(f"# Requested By: {report.requested_by}\n")
        buffer.write(f"# Classification: {report.classification_note}\n")
        buffer.write(f"# Disclaimer: {CLINICAL_DISCLAIMER}\n")

        writer = csv.DictWriter(buffer, fieldnames=report.columns)
        writer.writeheader()
        for row in report.rows:
            safe_row = {col: escape_csv_formula(row.get(col, "")) for col in report.columns}
            writer.writerow(safe_row)

        self._audit.log(
            action_type="REPORT_EXPORT_CSV",
            outcome=AuditOutcome.SUCCESS,
            actor_user_id=active_actor.user_id,
            actor_role=active_actor.role.value,
            entity_type="reports",
            entity_id=report.report_key,
            metadata={"row_count": len(report.rows)},
        )
        return buffer.getvalue().encode("utf-8-sig")

    def export_pdf_bytes(self, report: GeneratedReport, actor: SessionContext) -> bytes:
        """Export report as portable pure-Python PDF bytes using ReportLab."""
        active_actor = self._authorize_report(actor, report.report_key)

        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        pdf_buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            pdf_buffer,
            pagesize=landscape(A4),
            leftMargin=12 * mm,
            rightMargin=12 * mm,
            topMargin=14 * mm,
            bottomMargin=14 * mm,
            title=report.title,
        )
        styles = getSampleStyleSheet()
        meta_style = ParagraphStyle(
            "Meta", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#334E68")
        )
        cell_style = ParagraphStyle("Cell", parent=styles["Normal"], fontSize=6.8, leading=8.5)
        head_style = ParagraphStyle(
            "HeadCell",
            parent=styles["Normal"],
            fontSize=7,
            leading=8.5,
            textColor=colors.white,
        )

        elements: List[Any] = [
            Paragraph(f"<b>AI Suspension Recommender — {report.title}</b>", styles["Heading2"]),
            Paragraph(
                f"Generated (UTC): {report.generated_at.strftime('%Y-%m-%d %H:%M:%S')} | "
                f"Requested by: {report.requested_by} | Rows: {len(report.rows)}",
                meta_style,
            ),
            Paragraph(f"<b>{report.classification_note}</b>", meta_style),
            Paragraph(CLINICAL_DISCLAIMER, meta_style),
            Spacer(1, 6 * mm),
        ]

        if not report.rows:
            elements.append(Paragraph("No matching records found for this report.", styles["Normal"]))
        else:
            max_cols = report.columns[:10]
            table_data: List[List[Any]] = [
                [Paragraph(f"<b>{c.replace('_', ' ').title()}</b>", head_style) for c in max_cols]
            ]
            for row in report.rows[:250]:
                table_data.append(
                    [Paragraph(str(row.get(c, ""))[:120], cell_style) for c in max_cols]
                )
            table = Table(table_data, repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B5F7A")),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F7FA")]),
                        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("TOPPADDING", (0, 0), (-1, -1), 3),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ]
                )
            )
            elements.append(table)
            if len(report.rows) > 250:
                elements.append(Spacer(1, 3 * mm))
                elements.append(
                    Paragraph(
                        f"Note: PDF preview capped at first 250 of {len(report.rows)} rows. "
                        "Use CSV export for the complete filtered dataset.",
                        meta_style,
                    )
                )

        doc.build(elements)
        self._audit.log(
            action_type="REPORT_EXPORT_PDF",
            outcome=AuditOutcome.SUCCESS,
            actor_user_id=active_actor.user_id,
            actor_role=active_actor.role.value,
            entity_type="reports",
            entity_id=report.report_key,
            metadata={"row_count": len(report.rows)},
        )
        return pdf_buffer.getvalue()
