"""Module 5: Standalone Allergy & Excipient Safety Checker."""

from __future__ import annotations

import streamlit as st

from ui.components import outcome_badge, render_clinical_banners, require_any_permission, require_auth
from ui.context import get_app_container

st.set_page_config(page_title="Allergy Checker — AI Suspension Recommender", page_icon="🛡️", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(container, actor, ("safety:execute",), "Allergy Checker")

st.title("Allergy & Excipient Safety Checker")
render_clinical_banners(container)

patients = container.patients.search_patients(actor, limit=200)
products = container.products.search_products(limit=200)

if not patients or not products:
    st.info("Ensure at least one patient and one pharmaceutical product exist.")
    st.stop()

p_map = {f"{p.patient_code} — {p.display_label} [{p.allergy_assessment_status}]": p.id for p in patients}
prod_map = {f"{pr.product_code} — {pr.generic_name} ({pr.brand_name})": pr.id for pr in products}

col1, col2 = st.columns(2)
sel_p = col1.selectbox("Patient", list(p_map.keys()))
sel_pr = col2.selectbox("Pharmaceutical Product", list(prod_map.keys()))

if st.button("Run Allergy Check", type="primary"):
    report = container.safety.screen_patient_product(p_map[sel_p], prod_map[sel_pr], actor)
    st.subheader(f"Outcome: {outcome_badge(report.overall_outcome.value)}")
    for finding in report.findings:
        if finding.outcome.value == "CONFIRMED_INGREDIENT_MATCH":
            st.error(finding.message)
        elif finding.outcome.value == "POTENTIAL_INGREDIENT_MATCH":
            st.warning(finding.message)
        elif finding.outcome.value == "INFORMATION_UNAVAILABLE":
            st.warning(finding.message)
        else:
            st.success(finding.message)
    if report.data_gaps:
        st.caption("Recorded data gaps: " + " | ".join(report.data_gaps))
