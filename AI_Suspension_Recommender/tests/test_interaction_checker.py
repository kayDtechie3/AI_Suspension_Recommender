"""Phase 4 tests for Drug Interaction Checker and Contraindication Checker."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from database.database_manager import DatabaseManager
from database.models import Contraindication, InteractionScreeningResult, PatientCondition
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext
from modules.contraindication_checker import ContraindicationChecker
from modules.interaction_checker import InteractionChecker
from modules.pharmaceutical_manager import PharmaceuticalManager
from utils.validators import (
    ContraindicationSeverity,
    InteractionOutcome,
    UserCreateSchema,
    UserRole,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture()
def interaction_bundle(
    db_manager: DatabaseManager,
    auth_service: AuthenticationService,
    audit_logger: AuditLogger,
    seeded_admin_session: SessionContext,
):
    auth_service.create_user(
        UserCreateSchema(
            username="int_pharm",
            email="ip@example.org",
            full_name="Interaction Pharmacist",
            role=UserRole.PHARMACIST,
            password="Int!Password99",
        ),
        actor=seeded_admin_session,
    )
    pharm_ctx = auth_service.authenticate("int_pharm", "Int!Password99")
    pharm_mgr = PharmaceuticalManager(db_manager, auth_service, audit_logger)
    pharm_mgr.import_interactions_from_csv(
        (DATA_DIR / "interaction_template.csv").read_text(encoding="utf-8"),
        pharm_ctx,
    )
    checker = InteractionChecker(db_manager, auth_service, audit_logger)
    return db_manager, checker, pharm_ctx


def test_canonical_interaction_lookup_and_high_severity_flag(interaction_bundle) -> None:
    db_manager, checker, pharm_ctx = interaction_bundle

    # Reverse order (Warfarin, Ibuprofen) still matches canonical stored pair.
    report = checker.check_medication_list(["Warfarin", "Ibuprofen", "Lisinopril"], pharm_ctx)
    assert report.summary_outcome == InteractionOutcome.INTERACTION_FOUND
    assert report.has_interaction is True
    assert report.has_high_severity_interaction is True
    assert any(
        f.outcome == InteractionOutcome.INTERACTION_FOUND and f.drug_a == "ibuprofen"
        for f in report.findings
    )
    # Pair not in DB (lisinopril, warfarin) must report insufficient data, NOT safe.
    assert report.has_data_gaps is True

    with db_manager.session() as session:
        rows = session.scalars(select(InteractionScreeningResult)).all()
        assert len(rows) == 3


def test_missing_interaction_pair_emits_insufficient_data_warning(interaction_bundle) -> None:
    _, checker, pharm_ctx = interaction_bundle
    report = checker.check_medication_list(["cetirizine", "montelukast"], pharm_ctx)
    assert report.summary_outcome == InteractionOutcome.INTERACTION_DATA_INSUFFICIENT
    assert report.has_interaction is False
    assert report.has_data_gaps is True


def test_contraindication_checker_absolute_relative_and_resolved() -> None:
    checker = ContraindicationChecker()
    ci_rules = [
        Contraindication(
            product_id=1,
            condition_text="active peptic ulcer",
            normalized_condition="active peptic ulcer",
            severity=ContraindicationSeverity.ABSOLUTE.value,
            explanation="Demo absolute contraindication",
            reference_source="DEMO",
        ),
        Contraindication(
            product_id=1,
            condition_text="asthma",
            normalized_condition="asthma",
            severity=ContraindicationSeverity.RELATIVE.value,
            explanation="Demo relative contraindication",
            reference_source="DEMO",
        ),
    ]

    # Active absolute condition -> EXCLUDE.
    abs_rep = checker.evaluate(
        [
            PatientCondition(
                patient_id=1,
                condition_name="Active Peptic Ulcer",
                normalized_condition="active peptic ulcer",
                status="active",
            )
        ],
        ci_rules,
    )
    assert abs_rep.outcome == "ABSOLUTE_CONTRAINDICATION"
    assert abs_rep.is_hard_exclusion is True

    # Resolved condition must be ignored, leaving data_gap note.
    res_rep = checker.evaluate(
        [
            PatientCondition(
                patient_id=1,
                condition_name="Active Peptic Ulcer",
                normalized_condition="active peptic ulcer",
                status="resolved",
            )
        ],
        ci_rules,
    )
    assert res_rep.outcome == "NO_DOCUMENTED_CONTRAINDICATION"
    assert res_rep.data_gaps

    # Active relative condition -> FLAGGED.
    rel_rep = checker.evaluate(
        [
            PatientCondition(
                patient_id=1,
                condition_name="Asthma",
                normalized_condition="asthma",
                status="active",
            )
        ],
        ci_rules,
    )
    assert rel_rep.outcome == "RELATIVE_CONTRAINDICATION"
    assert rel_rep.requires_review_flag is True
