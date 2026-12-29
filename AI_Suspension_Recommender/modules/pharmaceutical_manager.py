"""Pharmaceutical suspension database manager, comparator, and CSV importer."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.database_manager import DatabaseManager
from database.models import (
    Contraindication,
    DrugInteraction,
    PharmaceuticalIndication,
    PharmaceuticalProduct,
    ProductIngredient,
    RecommendationResult,
)
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext, has_permission
from utils.helpers import parse_bool_flag, parse_optional_date, split_delimited_values
from utils.security import canonical_drug_pair, normalize_text
from utils.validators import (
    AuditOutcome,
    ContraindicationSchema,
    ContraindicationSeverity,
    DrugInteractionSchema,
    IngredientRole,
    PharmaceuticalProductCreateSchema,
    PharmaceuticalProductUpdateSchema,
    ProductIndicationSchema,
    ProductIngredientSchema,
    ProductStatus,
    VerificationStatus,
)


class DuplicateProductError(ValueError):
    """Raised when adding a product whose product_code already exists."""


class ProductNotFoundError(LookupError):
    """Raised when a pharmaceutical product record is not found."""


class ProductDeletionBlockedError(RuntimeError):
    """Raised when attempting hard deletion of a clinically referenced product."""


@dataclass
class CSVImportPreview:
    """Dry-run validation summary before committing CSV records."""

    valid_records: List[PharmaceuticalProductCreateSchema] = field(default_factory=list)
    errors: List[Dict[str, object]] = field(default_factory=list)
    duplicate_codes: List[str] = field(default_factory=list)


@dataclass
class InteractionCSVImportResult:
    """Result summary for drug interaction CSV import."""

    inserted_count: int = 0
    skipped_duplicates: int = 0
    errors: List[Dict[str, object]] = field(default_factory=list)


REQUIRED_FORMULARY_COLUMNS = frozenset(
    {
        "product_code",
        "generic_name",
        "brand_name",
        "api_name",
        "therapeutic_class",
        "pharmaceutical_category",
        "strength",
        "dosage_form",
        "route_of_administration",
    }
)


def _row_to_product_schema(row: Dict[str, str]) -> PharmaceuticalProductCreateSchema:
    """Map one CSV row dictionary into a validated product schema.

    Safety rule: CSV imports may only assign `demo` or `unverified` verification
    status; promoting a record to `verified` requires explicit pharmacist action.
    """
    raw_verify = (row.get("verification_status") or "unverified").strip().lower()
    verification_status = (
        VerificationStatus.DEMO
        if raw_verify == "demo"
        else VerificationStatus.UNVERIFIED
    )
    raw_status = (row.get("product_status") or "draft").strip().lower()
    product_status = (
        ProductStatus(raw_status)
        if raw_status in {s.value for s in ProductStatus}
        else ProductStatus.DRAFT
    )

    api_name = (row.get("api_name") or "").strip()
    ingredients: List[ProductIngredientSchema] = []
    if api_name:
        for api_part in split_delimited_values(api_name, delimiter="/"):
            ingredients.append(
                ProductIngredientSchema(
                    ingredient_name=api_part.strip(),
                    ingredient_role=IngredientRole.API,
                )
            )
    for excipient in split_delimited_values(row.get("excipients")):
        ingredients.append(
            ProductIngredientSchema(
                ingredient_name=excipient,
                ingredient_role=IngredientRole.EXCIPIENT,
            )
        )
    for tag in split_delimited_values(row.get("allergy_tags")):
        ingredients.append(
            ProductIngredientSchema(
                ingredient_name=tag,
                ingredient_role=IngredientRole.ALLERGEN_TAG,
                allergy_group=normalize_text(tag),
            )
        )

    ref_source = (row.get("reference_source") or "").strip() or None
    indications = [
        ProductIndicationSchema(
            indication_text=item,
            approval_status=verification_status.value,
            reference_source=ref_source,
        )
        for item in split_delimited_values(row.get("approved_indications"))
    ]

    contraindications: List[ContraindicationSchema] = []
    for item in split_delimited_values(row.get("contraindications_absolute")):
        contraindications.append(
            ContraindicationSchema(
                condition_text=item,
                severity=ContraindicationSeverity.ABSOLUTE,
                reference_source=ref_source,
            )
        )
    for item in split_delimited_values(row.get("contraindications_relative")):
        contraindications.append(
            ContraindicationSchema(
                condition_text=item,
                severity=ContraindicationSeverity.RELATIVE,
                reference_source=ref_source,
            )
        )

    return PharmaceuticalProductCreateSchema(
        product_code=row.get("product_code") or "",
        generic_name=row.get("generic_name") or "",
        brand_name=row.get("brand_name") or "",
        api_name=api_name,
        therapeutic_class=row.get("therapeutic_class") or "",
        pharmaceutical_category=row.get("pharmaceutical_category") or "",
        strength=row.get("strength") or "",
        dosage_form=row.get("dosage_form") or "",
        route_of_administration=row.get("route_of_administration") or "",
        adverse_effects=(row.get("adverse_effects") or "").strip() or None,
        storage_conditions=(row.get("storage_conditions") or "").strip() or None,
        manufacturer=(row.get("manufacturer") or "").strip() or None,
        regulatory_approval_info=(row.get("regulatory_approval_info") or "").strip() or None,
        reference_source=ref_source,
        last_verification_date=parse_optional_date(row.get("last_verification_date")),
        verification_status=verification_status,
        product_status=product_status,
        excipient_data_complete=parse_bool_flag(row.get("excipient_data_complete"), False),
        ingredients=ingredients,
        indications=indications,
        contraindications=contraindications,
    )


class PharmaceuticalManager:
    """CRUD, search, comparison, soft-deactivation, and CSV import for suspensions."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        auth_service: AuthenticationService,
        audit_logger: AuditLogger,
    ) -> None:
        self._db = db_manager
        self._auth = auth_service
        self._audit = audit_logger

    def _populate_children(
        self,
        product: PharmaceuticalProduct,
        ingredients: Optional[Sequence[ProductIngredientSchema]],
        indications: Optional[Sequence[ProductIndicationSchema]],
        contraindications: Optional[Sequence[ContraindicationSchema]],
    ) -> None:
        if ingredients is not None:
            product.ingredients.clear()
            seen_ing = set()
            for ing in ingredients:
                norm = normalize_text(ing.ingredient_name)
                key = (norm, ing.ingredient_role.value)
                if key in seen_ing:
                    continue
                seen_ing.add(key)
                product.ingredients.append(
                    ProductIngredient(
                        ingredient_name=ing.ingredient_name,
                        normalized_name=norm,
                        ingredient_role=ing.ingredient_role.value,
                        allergy_group=ing.allergy_group,
                    )
                )

        if indications is not None:
            product.indications.clear()
            seen_ind = set()
            for ind in indications:
                norm = normalize_text(ind.indication_text)
                if norm in seen_ind:
                    continue
                seen_ind.add(norm)
                product.indications.append(
                    PharmaceuticalIndication(
                        indication_text=ind.indication_text,
                        normalized_indication=norm,
                        approval_status=ind.approval_status,
                        reference_source=ind.reference_source,
                    )
                )

        if contraindications is not None:
            product.contraindications.clear()
            seen_ci = set()
            for ci in contraindications:
                norm = normalize_text(ci.condition_text)
                if norm in seen_ci:
                    continue
                seen_ci.add(norm)
                product.contraindications.append(
                    Contraindication(
                        condition_text=ci.condition_text,
                        normalized_condition=norm,
                        severity=ci.severity.value,
                        explanation=ci.explanation,
                        reference_source=ci.reference_source,
                    )
                )

    def add_product(
        self,
        payload: PharmaceuticalProductCreateSchema,
        actor: SessionContext,
    ) -> PharmaceuticalProduct:
        """Create a pharmaceutical suspension product (verifying requires product:verify)."""
        can_verify = has_permission(actor.role, "product:verify")
        active_actor = self._auth.require_permission(
            actor, "product:write_draft", entity_type="pharmaceutical_products"
        )
        verification = payload.verification_status
        if verification == VerificationStatus.VERIFIED and not can_verify:
            self._auth.require_permission(
                actor, "product:verify", entity_type="pharmaceutical_products"
            )

        with self._db.session() as db_session:
            product = PharmaceuticalProduct(
                product_code=payload.product_code,
                generic_name=payload.generic_name,
                brand_name=payload.brand_name,
                api_name=payload.api_name,
                therapeutic_class=payload.therapeutic_class,
                pharmaceutical_category=payload.pharmaceutical_category,
                strength=payload.strength,
                dosage_form=payload.dosage_form,
                route_of_administration=payload.route_of_administration,
                adverse_effects=payload.adverse_effects,
                storage_conditions=payload.storage_conditions,
                manufacturer=payload.manufacturer,
                regulatory_approval_info=payload.regulatory_approval_info,
                reference_source=payload.reference_source,
                last_verification_date=payload.last_verification_date,
                verification_status=verification.value,
                product_status=payload.product_status.value,
                excipient_data_complete=payload.excipient_data_complete,
            )
            self._populate_children(
                product, payload.ingredients, payload.indications, payload.contraindications
            )
            db_session.add(product)
            try:
                db_session.flush()
            except IntegrityError as exc:
                raise DuplicateProductError(
                    f"Product code '{payload.product_code}' already exists."
                ) from exc

            self._audit.log(
                action_type="PRODUCT_CREATE",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="pharmaceutical_products",
                entity_id=product.id,
                metadata={
                    "product_code": product.product_code,
                    "verification_status": product.verification_status,
                },
                session=db_session,
            )
            return product

    def update_product(
        self,
        product_id: int,
        payload: PharmaceuticalProductUpdateSchema,
        actor: SessionContext,
    ) -> List[str]:
        """Edit an existing pharmaceutical product and log modified fields."""
        active_actor = self._auth.require_permission(
            actor, "product:write_draft", entity_type="pharmaceutical_products", entity_id=product_id
        )
        updates = payload.model_dump(exclude_unset=True)
        if updates.get("verification_status") == VerificationStatus.VERIFIED:
            self._auth.require_permission(
                actor, "product:verify", entity_type="pharmaceutical_products", entity_id=product_id
            )

        changed_fields: List[str] = []
        with self._db.session() as db_session:
            stmt = (
                select(PharmaceuticalProduct)
                .options(
                    selectinload(PharmaceuticalProduct.ingredients),
                    selectinload(PharmaceuticalProduct.indications),
                    selectinload(PharmaceuticalProduct.contraindications),
                )
                .where(PharmaceuticalProduct.id == product_id)
            )
            product = db_session.scalar(stmt)
            if product is None:
                raise ProductNotFoundError(f"Product ID {product_id} was not found.")

            scalar_fields = (
                "generic_name",
                "brand_name",
                "api_name",
                "therapeutic_class",
                "pharmaceutical_category",
                "strength",
                "dosage_form",
                "route_of_administration",
                "adverse_effects",
                "storage_conditions",
                "manufacturer",
                "regulatory_approval_info",
                "reference_source",
                "last_verification_date",
                "excipient_data_complete",
            )
            for fname in scalar_fields:
                if fname in updates:
                    setattr(product, fname, updates[fname])
                    changed_fields.append(fname)

            if "verification_status" in updates and updates["verification_status"] is not None:
                product.verification_status = updates["verification_status"].value
                changed_fields.append("verification_status")
            if "product_status" in updates and updates["product_status"] is not None:
                product.product_status = updates["product_status"].value
                changed_fields.append("product_status")

            if (
                "ingredients" in updates
                or "indications" in updates
                or "contraindications" in updates
            ):
                self._populate_children(
                    product,
                    payload.ingredients if "ingredients" in updates else None,
                    payload.indications if "indications" in updates else None,
                    payload.contraindications if "contraindications" in updates else None,
                )
                for key in ("ingredients", "indications", "contraindications"):
                    if key in updates:
                        changed_fields.append(key)

            self._audit.log(
                action_type="PRODUCT_UPDATE",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="pharmaceutical_products",
                entity_id=product.id,
                metadata={
                    "product_code": product.product_code,
                    "changed_fields": sorted(changed_fields),
                },
                session=db_session,
            )
            return changed_fields

    def deactivate_product(self, product_id: int, actor: SessionContext) -> None:
        """Soft-deactivate a product so historical clinical sessions remain intact."""
        active_actor = self._auth.require_permission(
            actor, "product:deactivate", entity_type="pharmaceutical_products", entity_id=product_id
        )
        with self._db.session() as db_session:
            product = db_session.get(PharmaceuticalProduct, product_id)
            if product is None:
                raise ProductNotFoundError(f"Product ID {product_id} was not found.")
            product.product_status = ProductStatus.INACTIVE.value
            self._audit.log(
                action_type="PRODUCT_DEACTIVATE",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="pharmaceutical_products",
                entity_id=product.id,
                metadata={"product_code": product.product_code},
                session=db_session,
            )

    def delete_product_if_unreferenced(
        self,
        product_id: int,
        actor: SessionContext,
    ) -> None:
        """Hard-delete a product ONLY if no recommendation results reference it."""
        active_actor = self._auth.require_permission(
            actor, "product:deactivate", entity_type="pharmaceutical_products", entity_id=product_id
        )
        with self._db.session() as db_session:
            product = db_session.get(PharmaceuticalProduct, product_id)
            if product is None:
                raise ProductNotFoundError(f"Product ID {product_id} was not found.")
            ref_count = int(
                db_session.scalar(
                    select(func.count(RecommendationResult.id)).where(
                        RecommendationResult.product_id == product_id
                    )
                )
                or 0
            )
            if ref_count > 0:
                raise ProductDeletionBlockedError(
                    f"Cannot delete '{product.product_code}': referenced by {ref_count} "
                    "historical recommendation result(s). Deactivate instead."
                )
            code = product.product_code
            db_session.delete(product)
            self._audit.log(
                action_type="PRODUCT_DELETE",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="pharmaceutical_products",
                entity_id=product_id,
                metadata={"product_code": code},
                session=db_session,
            )

    def get_product_details(self, product_id: int) -> PharmaceuticalProduct:
        """Retrieve a product with eager-loaded ingredients, indications, and contraindications."""
        with self._db.session() as db_session:
            stmt = (
                select(PharmaceuticalProduct)
                .options(
                    selectinload(PharmaceuticalProduct.ingredients),
                    selectinload(PharmaceuticalProduct.indications),
                    selectinload(PharmaceuticalProduct.contraindications),
                )
                .where(PharmaceuticalProduct.id == product_id)
            )
            product = db_session.scalar(stmt)
            if product is None:
                raise ProductNotFoundError(f"Product ID {product_id} was not found.")
            return product

    def search_products(
        self,
        query: str = "",
        therapeutic_class: Optional[str] = None,
        pharmaceutical_category: Optional[str] = None,
        product_status: Optional[str] = None,
        verification_status: Optional[str] = None,
        limit: int = 200,
    ) -> List[PharmaceuticalProduct]:
        """Search by generic/brand/API name and filter by class, category, or status."""
        capped_limit = max(1, min(limit, 500))
        with self._db.session() as db_session:
            stmt = select(PharmaceuticalProduct).options(
                selectinload(PharmaceuticalProduct.ingredients),
                selectinload(PharmaceuticalProduct.indications),
                selectinload(PharmaceuticalProduct.contraindications),
            )
            if query.strip():
                pattern = f"%{query.strip()}%"
                stmt = stmt.where(
                    or_(
                        PharmaceuticalProduct.generic_name.ilike(pattern),
                        PharmaceuticalProduct.brand_name.ilike(pattern),
                        PharmaceuticalProduct.api_name.ilike(pattern),
                        PharmaceuticalProduct.product_code.ilike(pattern),
                    )
                )
            if therapeutic_class:
                stmt = stmt.where(PharmaceuticalProduct.therapeutic_class == therapeutic_class)
            if pharmaceutical_category:
                stmt = stmt.where(
                    PharmaceuticalProduct.pharmaceutical_category == pharmaceutical_category
                )
            if product_status:
                stmt = stmt.where(PharmaceuticalProduct.product_status == product_status)
            if verification_status:
                stmt = stmt.where(
                    PharmaceuticalProduct.verification_status == verification_status
                )
            stmt = stmt.order_by(PharmaceuticalProduct.generic_name).limit(capped_limit)
            return list(db_session.scalars(stmt).all())

    def list_filter_options(self) -> Dict[str, List[str]]:
        """Return distinct therapeutic classes and pharmaceutical categories from DB."""
        with self._db.session() as db_session:
            classes = sorted(
                r for r in db_session.scalars(select(PharmaceuticalProduct.therapeutic_class).distinct()) if r
            )
            categories = sorted(
                r for r in db_session.scalars(select(PharmaceuticalProduct.pharmaceutical_category).distinct()) if r
            )
            return {"therapeutic_classes": classes, "pharmaceutical_categories": categories}

    def compare_products(self, product_ids: Sequence[int]) -> List[Dict[str, object]]:
        """Return structured side-by-side comparison payload for 2–4 products."""
        unique_ids = list(dict.fromkeys(product_ids))
        if len(unique_ids) < 2 or len(unique_ids) > 4:
            raise ValueError("Select between 2 and 4 products to compare.")

        rows: List[Dict[str, object]] = []
        for pid in unique_ids:
            product = self.get_product_details(pid)
            rows.append(
                {
                    "product_id": product.id,
                    "product_code": product.product_code,
                    "generic_name": product.generic_name,
                    "brand_name": product.brand_name,
                    "api_name": product.api_name,
                    "therapeutic_class": product.therapeutic_class,
                    "pharmaceutical_category": product.pharmaceutical_category,
                    "strength": product.strength,
                    "dosage_form": product.dosage_form,
                    "route_of_administration": product.route_of_administration,
                    "excipients": [
                        i.ingredient_name
                        for i in product.ingredients
                        if i.ingredient_role == IngredientRole.EXCIPIENT.value
                    ],
                    "allergy_tags": [
                        i.ingredient_name
                        for i in product.ingredients
                        if i.ingredient_role == IngredientRole.ALLERGEN_TAG.value
                    ],
                    "excipient_data_complete": product.excipient_data_complete,
                    "indications": [ind.indication_text for ind in product.indications],
                    "contraindications": [
                        f"{ci.condition_text} ({ci.severity})" for ci in product.contraindications
                    ],
                    "verification_status": product.verification_status,
                    "last_verification_date": product.last_verification_date,
                    "reference_source": product.reference_source,
                    "product_status": product.product_status,
                }
            )
        return rows

    def has_demo_products(self) -> bool:
        """Return True if any demo-tagged pharmaceutical products exist."""
        with self._db.session() as db_session:
            count = int(
                db_session.scalar(
                    select(func.count(PharmaceuticalProduct.id)).where(
                        PharmaceuticalProduct.verification_status == VerificationStatus.DEMO.value
                    )
                )
                or 0
            )
            return count > 0

    def preview_csv_import(self, csv_text: str) -> CSVImportPreview:
        """Dry-run validate a formulary CSV string without writing to the database."""
        preview = CSVImportPreview()
        reader = csv.DictReader(io.StringIO(csv_text))
        headers = set(h.strip() for h in (reader.fieldnames or []) if h)
        missing_cols = sorted(REQUIRED_FORMULARY_COLUMNS - headers)
        if missing_cols:
            preview.errors.append(
                {
                    "row_number": 1,
                    "product_code": None,
                    "error": f"Missing required CSV columns: {', '.join(missing_cols)}",
                }
            )
            return preview

        with self._db.session() as db_session:
            existing_codes = set(
                db_session.scalars(select(PharmaceuticalProduct.product_code)).all()
            )

        seen_in_file = set()
        for row_num, raw_row in enumerate(reader, start=2):
            row = {k.strip(): (v or "") for k, v in raw_row.items() if k is not None}
            try:
                schema = _row_to_product_schema(row)
            except (ValidationError, ValueError) as exc:
                preview.errors.append(
                    {
                        "row_number": row_num,
                        "product_code": row.get("product_code"),
                        "error": str(exc),
                    }
                )
                continue

            if schema.product_code in existing_codes or schema.product_code in seen_in_file:
                preview.duplicate_codes.append(schema.product_code)
                continue

            seen_in_file.add(schema.product_code)
            preview.valid_records.append(schema)

        return preview

    def import_products_from_csv(
        self,
        csv_text: str,
        actor: SessionContext,
    ) -> Tuple[int, CSVImportPreview]:
        """Validate and transactionally import valid CSV rows into the formulary."""
        active_actor = self._auth.require_permission(
            actor, "product:write_draft", entity_type="pharmaceutical_products"
        )
        preview = self.preview_csv_import(csv_text)
        inserted = 0

        if preview.valid_records:
            with self._db.session() as db_session:
                for schema in preview.valid_records:
                    product = PharmaceuticalProduct(
                        product_code=schema.product_code,
                        generic_name=schema.generic_name,
                        brand_name=schema.brand_name,
                        api_name=schema.api_name,
                        therapeutic_class=schema.therapeutic_class,
                        pharmaceutical_category=schema.pharmaceutical_category,
                        strength=schema.strength,
                        dosage_form=schema.dosage_form,
                        route_of_administration=schema.route_of_administration,
                        adverse_effects=schema.adverse_effects,
                        storage_conditions=schema.storage_conditions,
                        manufacturer=schema.manufacturer,
                        regulatory_approval_info=schema.regulatory_approval_info,
                        reference_source=schema.reference_source,
                        last_verification_date=schema.last_verification_date,
                        verification_status=schema.verification_status.value,
                        product_status=schema.product_status.value,
                        excipient_data_complete=schema.excipient_data_complete,
                    )
                    self._populate_children(
                        product,
                        schema.ingredients,
                        schema.indications,
                        schema.contraindications,
                    )
                    db_session.add(product)
                    inserted += 1

                self._audit.log(
                    action_type="PRODUCT_CSV_IMPORT",
                    outcome=AuditOutcome.SUCCESS,
                    actor_user_id=active_actor.user_id,
                    actor_role=active_actor.role.value,
                    entity_type="pharmaceutical_products",
                    metadata={
                        "inserted_count": inserted,
                        "duplicate_count": len(preview.duplicate_codes),
                        "error_count": len(preview.errors),
                    },
                    session=db_session,
                )

        return inserted, preview

    def import_interactions_from_csv(
        self,
        csv_text: str,
        actor: SessionContext,
    ) -> InteractionCSVImportResult:
        """Import pairwise drug interaction CSV records in canonical alphabetical order."""
        active_actor = self._auth.require_permission(
            actor, "product:write_draft", entity_type="drug_interactions"
        )
        result = InteractionCSVImportResult()
        reader = csv.DictReader(io.StringIO(csv_text))

        with self._db.session() as db_session:
            existing_pairs = set(
                db_session.execute(
                    select(DrugInteraction.drug_a_normalized, DrugInteraction.drug_b_normalized)
                ).all()
            )
            for row_num, raw_row in enumerate(reader, start=2):
                row = {k.strip(): (v or "") for k, v in raw_row.items() if k is not None}
                try:
                    raw_verify = (row.get("verification_status") or "unverified").strip().lower()
                    schema = DrugInteractionSchema(
                        drug_a=row.get("drug_a") or "",
                        drug_b=row.get("drug_b") or "",
                        severity_level=row.get("severity_level") or "",
                        clinical_effect=row.get("clinical_effect") or "",
                        mechanism=(row.get("mechanism") or "").strip() or None,
                        management_note=(row.get("management_note") or "").strip() or None,
                        evidence_source=row.get("evidence_source") or "",
                        verification_status=(
                            VerificationStatus.DEMO
                            if raw_verify == "demo"
                            else VerificationStatus.UNVERIFIED
                        ),
                        last_verified_date=parse_optional_date(row.get("last_verified_date")),
                    )
                    pair = canonical_drug_pair(schema.drug_a, schema.drug_b)
                except (ValidationError, ValueError) as exc:
                    result.errors.append({"row_number": row_num, "error": str(exc)})
                    continue

                if pair in existing_pairs:
                    result.skipped_duplicates += 1
                    continue

                existing_pairs.add(pair)
                db_session.add(
                    DrugInteraction(
                        drug_a_normalized=pair[0],
                        drug_b_normalized=pair[1],
                        severity_level=schema.severity_level,
                        clinical_effect=schema.clinical_effect,
                        mechanism=schema.mechanism,
                        management_note=schema.management_note,
                        evidence_source=schema.evidence_source,
                        verification_status=schema.verification_status.value,
                        last_verified_date=schema.last_verified_date,
                    )
                )
                result.inserted_count += 1

            self._audit.log(
                action_type="INTERACTION_CSV_IMPORT",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=active_actor.user_id,
                actor_role=active_actor.role.value,
                entity_type="drug_interactions",
                metadata={
                    "inserted_count": result.inserted_count,
                    "skipped_duplicates": result.skipped_duplicates,
                    "error_count": len(result.errors),
                },
                session=db_session,
            )

        return result
