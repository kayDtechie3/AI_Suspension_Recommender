"""Module 6: Standalone Drug Interaction Checker."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ui.components import outcome_badge, render_clinical_banners, require_any_permission, require_auth
from ui.context import get_app_container
from utils.helpers import split_delimited_values

st.set_page_config(page_title="Drug Interaction Checker — AI Suspension Recommender", page_icon="⚗️", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(container, actor, ("safety:execute",), "Drug Interaction Checker")

st.title("Drug Interaction Checker")
render_clinical_banners(container)

mode = st.radio("Check Mode", ["Manual Medication List", "From Patient Active Medications"], horizontal=True)
patient_id = None
meds_to_check = []

if mode == "Manual Medication List":
    raw = st.text_input(
        "Enter generic medication names (semicolon-separated)",
        placeholder="ibuprofen;warfarin;lisinopril",
    )
    meds_to_check = split_delimited_values(raw)
else:
    patients = container.patients.search_patients(actor, limit=200)
    if not patients:
        st.info("No patients registered.")
    else:
        p_map = {f"{p.patient_code} — {p.display_label}": p.id for p in patients}
        sel_p = st.selectbox("Select Patient", list(p_map.keys()))
        patient_id = p_map[sel_p]
        med_objs = container.patients.get_active_medications(patient_id)
        meds_to_check = [m.generic_name for m in med_objs]
        st.write("Active medications:", ", ".join(meds_to_check) or "None documented")
        extra = st.text_input("Add candidate generic drug to test (optional)", placeholder="ibuprofen")
        if extra.strip():
            meds_to_check.append(extra.strip())

if st.button("Check Interactions", type="primary"):
    try:
        report = container.interactions.check_medication_list(meds_to_check, actor, patient_id=patient_id)
        st.subheader(f"Summary: {outcome_badge(report.summary_outcome.value)}")
        for note in report.notes:
            st.warning(note)
        if report.findings:
            df = pd.DataFrame(
                [
                    {
                        "Drug A": f.drug_a,
                        "Drug B": f.drug_b,
                        "Outcome": outcome_badge(f.outcome.value),
                        "Severity": f.severity_level,
                        "Explanation": f.explanation,
                        "Source": f.evidence_source or "—",
                    }
                    for f in report.findings
                ]
            )
            st.dataframe(df, use_container_width=True, hide_index=True)
    except Exception as exc:
        st.error(str(exc))
