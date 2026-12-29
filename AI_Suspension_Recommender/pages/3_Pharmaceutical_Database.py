"""Module 3: Pharmaceutical Suspension Database & CSV Importer."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from modules.authentication import has_permission
from ui.components import (
    render_clinical_banners,
    require_any_permission,
    require_auth,
    verification_badge,
)
from ui.context import get_app_container
from utils.helpers import split_delimited_values
from utils.validators import (
    IngredientRole,
    PharmaceuticalProductCreateSchema,
    ProductIndicationSchema,
    ProductIngredientSchema,
    ProductStatus,
    VerificationStatus,
)

st.set_page_config(page_title="Pharmaceutical Database — AI Suspension Recommender", page_icon="💊", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(container, actor, ("product:read",), "Pharmaceutical Database")

st.title("Pharmaceutical Suspension Database")
render_clinical_banners(container)

can_write = has_permission(actor.role, "product:write_draft")
can_deactivate = has_permission(actor.role, "product:deactivate")

tab_browse, tab_compare, tab_add, tab_import = st.tabs(
    ["Search & Filter", "Compare Products", "Add Product", "CSV Import & Demo Seed"]
)

with tab_browse:
    filters = container.products.list_filter_options()
    fc1, fc2, fc3, fc4 = st.columns(4)
    q = fc1.text_input("Search generic, brand, API, or code")
    sel_class = fc2.selectbox("Therapeutic Class", ["All"] + filters["therapeutic_classes"])
    sel_cat = fc3.selectbox("Pharmaceutical Category", ["All"] + filters["pharmaceutical_categories"])
    sel_status = fc4.selectbox("Product Status", ["All", "active", "inactive", "draft"])

    products = container.products.search_products(
        query=q,
        therapeutic_class=None if sel_class == "All" else sel_class,
        pharmaceutical_category=None if sel_cat == "All" else sel_cat,
        product_status=None if sel_status == "All" else sel_status,
    )
    if products:
        df = pd.DataFrame(
            [
                {
                    "ID": p.id,
                    "Code": p.product_code,
                    "Generic Name": p.generic_name,
                    "Brand": p.brand_name,
                    "API": p.api_name,
                    "Class": p.therapeutic_class,
                    "Strength": p.strength,
                    "Form": p.dosage_form,
                    "Status": p.product_status,
                    "Verification": verification_badge(p.verification_status),
                }
                for p in products
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)

        selected_code = st.selectbox("Inspect Product Details", [p.product_code for p in products])
        detail = next(p for p in products if p.product_code == selected_code)
        with st.expander(f"Details: {detail.generic_name} ({detail.brand_name})", expanded=False):
            st.write("**Verification:**", verification_badge(detail.verification_status))
            st.write("**Route:**", detail.route_of_administration, "| **Strength:**", detail.strength)
            st.write("**Indications:**", ", ".join(i.indication_text for i in detail.indications) or "—")
            st.write(
                "**Contraindications:**",
                ", ".join(f"{c.condition_text} ({c.severity})" for c in detail.contraindications) or "—",
            )
            st.write(
                "**Excipients:**",
                ", ".join(
                    i.ingredient_name
                    for i in detail.ingredients
                    if i.ingredient_role == IngredientRole.EXCIPIENT.value
                )
                or "—",
            )
            st.write("**Excipient Data Complete:**", "Yes" if detail.excipient_data_complete else "No (triggers INFORMATION_UNAVAILABLE)")
            st.write("**Reference Source:**", detail.reference_source or "—")
            st.write("**Storage:**", detail.storage_conditions or "—")
            st.write("**Manufacturer:**", detail.manufacturer or "—")
            if can_deactivate and detail.product_status != ProductStatus.INACTIVE.value:
                if st.button(f"Deactivate {detail.product_code}"):
                    container.products.deactivate_product(detail.id, actor)
                    st.success("Product soft-deactivated.")
                    st.rerun()
    else:
        st.info("No products match the current filters.")

with tab_compare:
    all_prods = container.products.search_products(limit=200)
    if len(all_prods) < 2:
        st.info("Add or import at least 2 products to compare side by side.")
    else:
        label_map = {f"{p.product_code} — {p.brand_name} ({p.generic_name})": p.id for p in all_prods}
        chosen = st.multiselect("Select 2 to 4 products", list(label_map.keys()), max_selections=4)
        if len(chosen) >= 2:
            rows = container.products.compare_products([label_map[k] for k in chosen])
            st.dataframe(pd.DataFrame(rows).set_index("product_code").T, use_container_width=True)

with tab_add:
    if not can_write:
        st.warning("Your role has read-only access to the pharmaceutical database.")
    else:
        with st.form("add_product_form"):
            c1, c2 = st.columns(2)
            with c1:
                code = st.text_input("Product Code *", placeholder="SUSP-001")
                generic = st.text_input("Generic Name *")
                brand = st.text_input("Brand Name *")
                api = st.text_input("Active Pharmaceutical Ingredient (API) *")
                t_class = st.text_input("Therapeutic Class *")
            with c2:
                category = st.text_input("Pharmaceutical Category *", value="Oral Suspension")
                strength = st.text_input("Strength *", placeholder="120 mg/5 mL")
                d_form = st.text_input("Dosage Form *", value="Oral suspension")
                route = st.text_input("Route *", value="Oral")
                exc_complete = st.checkbox("Excipient list verified complete")
            exc_raw = st.text_input("Excipients (semicolon-separated)")
            ind_raw = st.text_input("Approved Indications (semicolon-separated)")
            ref_src = st.text_input("Reference Source")
            v_status = st.selectbox("Verification Status", ["unverified", "demo"])
            if st.form_submit_button("Add Product", type="primary"):
                try:
                    ings = [ProductIngredientSchema(ingredient_name=api, ingredient_role=IngredientRole.API)]
                    ings.extend(
                        ProductIngredientSchema(ingredient_name=e, ingredient_role=IngredientRole.EXCIPIENT)
                        for e in split_delimited_values(exc_raw)
                    )
                    inds = [
                        ProductIndicationSchema(indication_text=i, approval_status=v_status, reference_source=ref_src or None)
                        for i in split_delimited_values(ind_raw)
                    ]
                    container.products.add_product(
                        PharmaceuticalProductCreateSchema(
                            product_code=code,
                            generic_name=generic,
                            brand_name=brand,
                            api_name=api,
                            therapeutic_class=t_class,
                            pharmaceutical_category=category,
                            strength=strength,
                            dosage_form=d_form,
                            route_of_administration=route,
                            reference_source=ref_src or None,
                            verification_status=VerificationStatus(v_status),
                            product_status=ProductStatus.ACTIVE,
                            excipient_data_complete=exc_complete,
                            ingredients=ings,
                            indications=inds,
                        ),
                        actor,
                    )
                    st.success(f"Added product `{code}`.")
                except (ValidationError, Exception) as exc:
                    st.error(str(exc))

with tab_import:
    if not can_write:
        st.warning("Your role cannot import formulary records.")
    else:
        st.markdown("#### Quick Development Seed (Clearly Marked DEMO)")
        if st.button("Load Sample DEMO Formulary & Interaction Templates"):
            data_dir = Path(__file__).resolve().parent.parent / "data"
            f_ins, f_prev = container.products.import_products_from_csv(
                (data_dir / "formulary_template.csv").read_text(encoding="utf-8"), actor
            )
            i_res = container.products.import_interactions_from_csv(
                (data_dir / "interaction_template.csv").read_text(encoding="utf-8"), actor
            )
            st.success(
                f"Imported {f_ins} demo product(s) ({len(f_prev.duplicate_codes)} duplicate(s) skipped) "
                f"and {i_res.inserted_count} demo interaction(s)."
            )
            st.rerun()

        st.divider()
        st.markdown("#### Upload Custom Formulary CSV (Dry-Run Preview + Commit)")
        uploaded = st.file_uploader("Select formulary CSV", type=["csv"])
        if uploaded is not None:
            csv_text = uploaded.getvalue().decode("utf-8", errors="replace")
            preview = container.products.preview_csv_import(csv_text)
            st.write(
                f"Valid new rows: **{len(preview.valid_records)}** | "
                f"Duplicate codes skipped: **{len(preview.duplicate_codes)}** | "
                f"Errors: **{len(preview.errors)}**"
            )
            if preview.errors:
                st.dataframe(pd.DataFrame(preview.errors), use_container_width=True, hide_index=True)
            if preview.valid_records and st.button("Commit Valid CSV Rows", type="primary"):
                count, _ = container.products.import_products_from_csv(csv_text, actor)
                st.success(f"Committed {count} product record(s) as draft/unverified or demo.")
                st.rerun()
