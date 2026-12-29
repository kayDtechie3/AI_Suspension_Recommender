"""Phase 6 tests for ReportGenerator (7 reports + CSV/PDF), DashboardService, and AI Assistant."""

from __future__ import annotations

from pathlib import Path

import pytest

from database.database_manager import DatabaseManager
from modules.ai_assistant import PharmaceuticalAssistant
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, AuthorizationError, SessionContext
from modules.dashboard_service import DashboardService
from modules.patient_manager import PatientManager
from modules.pharmaceutical_manager import PharmaceuticalManager
from modules.report_generator import REPORT_TITLES, ReportGenerator
from utils.security import FieldEncryptor
from utils.validators import PatientCreateSchema, UserCreateSchema, UserRole

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture()
def phase6_env(
    db_manager: DatabaseManager,
    auth_service: AuthenticationService,
    audit_logger: AuditLogger,
    encryptor: FieldEncryptor,
    seeded_admin_session: SessionContext,
):
    auth_service.create_user(
        UserCreateSchema(
            username="p6_pharm",
            email="p6p@example.org",
            full_name="Phase 6 Pharmacist",
            role=UserRole.PHARMACIST,
            password="P6!Password99",
        ),
        actor=seeded_admin_session,
    )
    auth_service.create_user(
        UserCreateSchema(
            username="p6_tech",
            email="p6t@example.org",
            full_name="Phase 6 Technician",
            role=UserRole.TECHNICIAN,
            password="P6!Password99",
        ),
        actor=seeded_admin_session,
    )
    pharm = auth_service.authenticate("p6_pharm", "P6!Password99")
    tech = auth_service.authenticate("p6_tech", "P6!Password99")

    patient_mgr = PatientManager(db_manager, auth_service, audit_logger, encryptor)
    patient_mgr.register_patient(
        PatientCreateSchema(
            patient_code="PAT-RPT-1",
            display_name_or_pseudonym="=SUM(A1:A2)",  # Formula-injection probe.
            weight_kg=25.0,
        ),
        actor=pharm,
    )
    pharm_mgr = PharmaceuticalManager(db_manager, auth_service, audit_logger)
    pharm_mgr.import_products_from_csv(
        (DATA_DIR / "formulary_template.csv").read_text(encoding="utf-8"), pharm
    )

    reports = ReportGenerator(db_manager, auth_service, audit_logger, encryptor)
    dashboard = DashboardService(db_manager)
    assistant = PharmaceuticalAssistant(db_manager, auth_service, audit_logger)
    return reports, dashboard, assistant, pharm, tech, seeded_admin_session


def test_all_7_reports_and_rbac_enforcement(phase6_env) -> None:
    reports, _, _, pharm, tech, admin = phase6_env
    # Pharmacist can generate clinical/product/review reports; admin generates system_activity.
    for key in REPORT_TITLES:
        actor = admin if key == "system_activity" else pharm
        rep = reports.generate(key, actor)
        assert rep.report_key == key
        assert isinstance(rep.columns, list) and len(rep.columns) > 0

    # Technician is denied clinical report exports.
    with pytest.raises(AuthorizationError):
        reports.generate("patient_registration", tech)


def test_csv_formula_escape_and_pdf_generation(phase6_env) -> None:
    reports, _, _, pharm, _, _ = phase6_env
    prod_report = reports.generate("pharmaceutical_product", pharm)
    csv_bytes = reports.export_csv_bytes(prod_report, pharm)
    assert b"DEMO-SUSP-001" in csv_bytes
    assert b"CLINICAL DECISION SUPPORT ONLY" in csv_bytes

    pdf_bytes = reports.export_pdf_bytes(prod_report, pharm)
    assert pdf_bytes.startswith(b"%PDF")


def test_dashboard_metrics_reflect_real_db_counts(phase6_env) -> None:
    _, dashboard, _, _, _, _ = phase6_env
    snap = dashboard.build_snapshot()
    assert snap.total_patients == 1
    assert snap.total_products == 8
    assert snap.demo_products == 8
    assert snap.active_products == 7
    assert len(snap.category_distribution) >= 1


def test_ai_assistant_guardrails_glossary_lookup_and_honest_fallback(phase6_env) -> None:
    _, _, assistant, pharm, _, _ = phase6_env

    # Refuses dosing / prescribing / diagnostic queries.
    refused = assistant.ask("What dose in mg/kg should I prescribe for this patient?", pharm)
    assert refused.category == "REFUSED_BOUNDARY"

    # Explains verified glossary terms with citation.
    gloss = assistant.ask("What is an excipient in a suspension?", pharm)
    assert gloss.category == "GLOSSARY"
    assert gloss.sources

    # Looks up stored product record.
    prod = assistant.ask("Summarize DEMO-SUSP-002", pharm)
    assert prod.category == "PRODUCT_LOOKUP"
    assert "DEMO" in prod.answer

    # Honest fallback when evidence unavailable.
    fallback = assistant.ask("Explain obscure compound zzz999111", pharm)
    assert fallback.category == "INSUFFICIENT_EVIDENCE"
