"""Phase 3 tests for PharmaceuticalManager: CRUD, compare, safeguards, and CSV import."""

from __future__ import annotations

from pathlib import Path

import pytest

from database.database_manager import DatabaseManager
from database.models import Patient, RecommendationResult, RecommendationSession
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, AuthorizationError, SessionContext
from modules.pharmaceutical_manager import (
    DuplicateProductError,
    PharmaceuticalManager,
    ProductDeletionBlockedError,
)
from utils.validators import (
    IngredientRole,
    PharmaceuticalProductCreateSchema,
    ProductIngredientSchema,
    ProductStatus,
    UserCreateSchema,
    UserRole,
    VerificationStatus,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture()
def pharm_manager(
    db_manager: DatabaseManager,
    auth_service: AuthenticationService,
    audit_logger: AuditLogger,
) -> PharmaceuticalManager:
    return PharmaceuticalManager(db_manager, auth_service, audit_logger)


@pytest.fixture()
def pharmacist_session(
    auth_service: AuthenticationService,
    seeded_admin_session: SessionContext,
) -> SessionContext:
    auth_service.create_user(
        UserCreateSchema(
            username="lead_pharm",
            email="leadpharm@example.org",
            full_name="Lead Pharmacist",
            role=UserRole.PHARMACIST,
            password="Lead!Password99",
        ),
        actor=seeded_admin_session,
    )
    return auth_service.authenticate("lead_pharm", "Lead!Password99")


@pytest.fixture()
def tech_session(
    auth_service: AuthenticationService,
    seeded_admin_session: SessionContext,
) -> SessionContext:
    auth_service.create_user(
        UserCreateSchema(
            username="pharm_tech",
            email="pt@example.org",
            full_name="Pharm Tech",
            role=UserRole.TECHNICIAN,
            password="Tech!Password99",
        ),
        actor=seeded_admin_session,
    )
    return auth_service.authenticate("pharm_tech", "Tech!Password99")


def test_import_demo_formulary_csv_and_search_compare(
    pharm_manager: PharmaceuticalManager,
    pharmacist_session: SessionContext,
) -> None:
    csv_text = (DATA_DIR / "formulary_template.csv").read_text(encoding="utf-8")
    inserted, preview = pharm_manager.import_products_from_csv(csv_text, pharmacist_session)
    assert inserted == 8
    assert preview.errors == []
    assert pharm_manager.has_demo_products() is True

    # Re-import detects duplicates and inserts 0.
    inserted_again, preview_again = pharm_manager.import_products_from_csv(
        csv_text, pharmacist_session
    )
    assert inserted_again == 0
    assert len(preview_again.duplicate_codes) == 8

    # Search by generic/brand and filter by class.
    found = pharm_manager.search_products(query="DemoTemp")
    assert len(found) == 2

    compared = pharm_manager.compare_products([found[0].id, found[1].id])
    assert len(compared) == 2
    assert all(item["verification_status"] == "demo" for item in compared)

    # Compare rejects < 2 or > 4.
    with pytest.raises(ValueError):
        pharm_manager.compare_products([found[0].id])


def test_csv_import_never_auto_promotes_to_verified(
    pharm_manager: PharmaceuticalManager,
    pharmacist_session: SessionContext,
) -> None:
    sneaky_csv = (
        "product_code,generic_name,brand_name,api_name,therapeutic_class,"
        "pharmaceutical_category,strength,dosage_form,route_of_administration,verification_status\n"
        "TEST-CSV-99,Test Susp,TestBrand,TestAPI,DemoClass,Oral Suspension,100 mg/5 mL,Oral suspension,Oral,verified\n"
    )
    inserted, _ = pharm_manager.import_products_from_csv(sneaky_csv, pharmacist_session)
    assert inserted == 1
    row = pharm_manager.search_products(query="TEST-CSV-99")[0]
    assert row.verification_status == VerificationStatus.UNVERIFIED.value


def test_import_demo_interactions_csv(
    pharm_manager: PharmaceuticalManager,
    pharmacist_session: SessionContext,
) -> None:
    csv_text = (DATA_DIR / "interaction_template.csv").read_text(encoding="utf-8")
    res = pharm_manager.import_interactions_from_csv(csv_text, pharmacist_session)
    assert res.inserted_count == 5
    assert res.errors == []

    dup_res = pharm_manager.import_interactions_from_csv(csv_text, pharmacist_session)
    assert dup_res.inserted_count == 0
    assert dup_res.skipped_duplicates == 5


def test_duplicate_and_soft_deactivation_safeguard(
    pharm_manager: PharmaceuticalManager,
    pharmacist_session: SessionContext,
    tech_session: SessionContext,
    db_manager: DatabaseManager,
) -> None:
    product = pharm_manager.add_product(
        PharmaceuticalProductCreateSchema(
            product_code="PROD-REF-1",
            generic_name="Referenced Demo Susp",
            brand_name="RefDemo",
            api_name="DemoAPI",
            therapeutic_class="Demo",
            pharmaceutical_category="Oral Suspension",
            strength="50 mg/5 mL",
            dosage_form="Oral suspension",
            route_of_administration="Oral",
            verification_status=VerificationStatus.DEMO,
            product_status=ProductStatus.ACTIVE,
            ingredients=[
                ProductIngredientSchema(
                    ingredient_name="DemoAPI", ingredient_role=IngredientRole.API
                )
            ],
        ),
        actor=pharmacist_session,
    )

    with pytest.raises(DuplicateProductError):
        pharm_manager.add_product(
            PharmaceuticalProductCreateSchema(
                product_code="PROD-REF-1",
                generic_name="Dup",
                brand_name="Dup",
                api_name="DemoAPI",
                therapeutic_class="Demo",
                pharmaceutical_category="Oral Suspension",
                strength="50 mg/5 mL",
                dosage_form="Oral suspension",
                route_of_administration="Oral",
            ),
            actor=pharmacist_session,
        )

    # Technician cannot modify formulary.
    with pytest.raises(AuthorizationError):
        pharm_manager.deactivate_product(product.id, tech_session)

    # Link product to a historical recommendation result -> hard delete must fail.
    with db_manager.session() as session:
        patient = Patient(
            patient_code="PAT-REF-1",
            display_name_enc="enc:v1:sample",
            created_by=pharmacist_session.user_id,
        )
        session.add(patient)
        session.flush()
        rec_s = RecommendationSession(
            session_code="REC-REF-1",
            patient_id=patient.id,
            requested_by=pharmacist_session.user_id,
            indication_input="demo",
            algorithm_version="1.0.0",
            weight_profile_version="DEV",
        )
        session.add(rec_s)
        session.flush()
        session.add(
            RecommendationResult(
                session_id=rec_s.id,
                product_id=product.id,
                eligibility_status="ELIGIBLE",
                rank_position=1,
                total_score=0.5,
                allergy_outcome="NO_DOCUMENTED_MATCH",
                interaction_summary_outcome="INTERACTION_DATA_INSUFFICIENT",
                contraindication_outcome="NONE",
                verification_status_snapshot="demo",
            )
        )

    with pytest.raises(ProductDeletionBlockedError):
        pharm_manager.delete_product_if_unreferenced(product.id, pharmacist_session)

    pharm_manager.deactivate_product(product.id, pharmacist_session)
    deactivated = pharm_manager.get_product_details(product.id)
    assert deactivated.product_status == ProductStatus.INACTIVE.value
