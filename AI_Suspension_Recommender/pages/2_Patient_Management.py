"""Module 2: Patient Management System."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from modules.authentication import has_permission
from ui.components import render_clinical_banners, require_any_permission, require_auth
from ui.context import get_app_container
from utils.validators import (
    AllergenType,
    AllergyAssessmentStatus,
    PatientAllergySchema,
    PatientConditionSchema,
    PatientCreateSchema,
    PatientMedicationSchema,
    PatientUpdateSchema,
)

st.set_page_config(page_title="Patient Management — AI Suspension Recommender", page_icon="🧑", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(
    container, actor, ("patient:read", "patient:read_masked"), "Patient Management"
)

st.title("Patient Management System")
render_clinical_banners(container)

can_clinical_write = has_permission(actor.role, "patient:clinical_write")
tab_search, tab_register, tab_profile = st.tabs(
    ["Search Patients", "Register New Patient", "Patient Profile & History"]
)

with tab_search:
    query = st.text_input("Search by Patient ID or pseudonym", placeholder="e.g., DEMO-PAT-001")
    rows = container.patients.search_patients(actor, query=query, limit=100)
    if rows:
        df = pd.DataFrame(
            [
                {
                    "ID": r.id,
                    "Patient Code": r.patient_code,
                    "Name / Pseudonym": r.display_label,
                    "Age (yrs)": r.age_years,
                    "Sex": r.sex or "—",
                    "Weight (kg)": r.weight_kg,
                    "Allergy Status": r.allergy_assessment_status,
                    "Consent": "Yes" if r.consent_recorded else "No",
                }
                for r in rows
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.info("No matching patients found.")

with tab_register:
    st.subheader("Register New Patient")
    with st.form("register_patient_form"):
        c1, c2 = st.columns(2)
        with c1:
            p_code = st.text_input("Patient ID / Code *", placeholder="PAT-2026-0001")
            p_name = st.text_input("Name or Pseudonymous Identifier *", placeholder="Synth Patient A")
            p_dob = st.date_input("Date of Birth (optional)", value=None, max_value=date.today())
            p_sex = st.selectbox("Sex (where clinically relevant)", ["", "Female", "Male", "Other / Unspecified"])
        with c2:
            p_weight = st.number_input("Weight (kg, optional)", min_value=0.0, max_value=500.0, value=0.0, step=0.1)
            p_allergy_status = st.selectbox(
                "Allergy Assessment Status *",
                [AllergyAssessmentStatus.UNKNOWN.value, AllergyAssessmentStatus.NONE_VERIFIED.value, AllergyAssessmentStatus.DOCUMENTED.value],
            )
            p_consent = st.checkbox("Consent recorded (NDPA 2023 governance)")
        p_history = st.text_area("Relevant Clinical History (encrypted at rest)")
        p_notes = st.text_area("Additional Clinical Notes (encrypted at rest)")
        submitted = st.form_submit_button("Register Patient", type="primary")

    if submitted:
        try:
            payload = PatientCreateSchema(
                patient_code=p_code,
                display_name_or_pseudonym=p_name,
                date_of_birth=p_dob,
                sex=p_sex or None,
                weight_kg=p_weight if p_weight > 0 else None,
                allergy_assessment_status=AllergyAssessmentStatus(p_allergy_status),
                clinical_history=p_history or None,
                clinical_notes=p_notes or None,
                consent_recorded=p_consent,
            )
            res = container.patients.register_patient(payload, actor)
            st.success(f"Registered patient `{res['patient_code']}` (DB ID: {res['patient_id']}).")
            if res["duplicate_warnings"]:
                st.warning(
                    "Soft duplicate check: similar record(s) exist with matching pseudonym and DOB: "
                    + ", ".join(res["duplicate_warnings"])
                )
        except (ValidationError, Exception) as exc:
            st.error(str(exc))

with tab_profile:
    all_patients = container.patients.search_patients(actor, limit=200)
    if not all_patients:
        st.info("Register a patient first to inspect or update clinical records.")
    else:
        options = {f"{p.patient_code} — {p.display_label}": p.id for p in all_patients}
        selected_label = st.selectbox("Select Patient", list(options.keys()))
        profile = container.patients.get_patient_profile(options[selected_label], actor)

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Patient Code", profile.patient_code)
        m2.metric("Weight (kg)", profile.weight_kg if profile.weight_kg else "Missing")
        m3.metric("Age (yrs)", profile.age_years if profile.age_years is not None else "Missing")
        m4.metric("Allergy Status", profile.allergy_assessment_status)

        if profile.is_masked:
            st.caption("Sensitive clinical history and notes are masked for your role.")
        else:
            with st.expander("Clinical History & Notes"):
                st.write("**History:**", profile.clinical_history or "—")
                st.write("**Notes:**", profile.clinical_notes or "—")
                with st.form("update_patient_weight"):
                    new_wt = st.number_input(
                        "Update Weight (kg)", min_value=0.1, max_value=500.0,
                        value=float(profile.weight_kg or 10.0), step=0.1
                    )
                    new_notes = st.text_area("Update Notes", value=profile.clinical_notes or "")
                    if st.form_submit_button("Save Updates"):
                        try:
                            container.patients.update_patient(
                                profile.id,
                                PatientUpdateSchema(weight_kg=new_wt, clinical_notes=new_notes or None),
                                actor,
                            )
                            st.success("Patient profile updated.")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

        c_alg, c_cond, c_med = st.columns(3)
        with c_alg:
            st.markdown("#### Allergies")
            if profile.allergies:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Allergen": a.allergen_name,
                                "Type": a.allergen_type,
                                "Severity": a.severity or "—",
                                "Status": a.verification_status,
                            }
                            for a in profile.allergies
                            if a.is_active
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.caption("No active documented allergies.")

            with st.form("add_allergy_form"):
                alg_name = st.text_input("Allergen Name")
                alg_type = st.selectbox("Type", [t.value for t in AllergenType])
                alg_sev = st.text_input("Severity (optional)", placeholder="moderate / severe")
                if st.form_submit_button("Add Allergy"):
                    try:
                        container.patients.add_allergy(
                            profile.id,
                            PatientAllergySchema(
                                allergen_name=alg_name,
                                allergen_type=AllergenType(alg_type),
                                severity=alg_sev or None,
                            ),
                            actor,
                        )
                        st.success("Allergy recorded.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

            if can_clinical_write and not any(a.is_active for a in profile.allergies):
                if st.button("Confirm No Known Allergies (Verified)"):
                    try:
                        container.patients.mark_no_known_allergies_verified(profile.id, actor)
                        st.success("Marked NONE_VERIFIED.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

        with c_cond:
            st.markdown("#### Medical Conditions")
            if profile.conditions:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"Condition": c.condition_name, "Status": c.status}
                            for c in profile.conditions
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.caption("No conditions recorded.")

            with st.form("add_condition_form"):
                cond_name = st.text_input("Condition Name")
                cond_status = st.selectbox("Status", ["active", "resolved"])
                if st.form_submit_button("Add Condition"):
                    try:
                        container.patients.add_condition(
                            profile.id,
                            PatientConditionSchema(condition_name=cond_name, status=cond_status),
                            actor,
                        )
                        st.success("Condition recorded.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

        with c_med:
            st.markdown("#### Medications")
            if profile.medications:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Generic": m.generic_name,
                                "Active": "Yes" if m.is_active else "No",
                                "Start": str(m.start_date or "—"),
                            }
                            for m in profile.medications
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.caption("No medications recorded.")

            with st.form("add_med_form"):
                med_name = st.text_input("Generic Medication Name")
                med_start = st.date_input("Start Date (optional)", value=None)
                if st.form_submit_button("Add Medication"):
                    try:
                        container.patients.add_medication(
                            profile.id,
                            PatientMedicationSchema(generic_name=med_name, start_date=med_start),
                            actor,
                        )
                        st.success("Medication recorded.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

        st.divider()
        st.markdown("#### Previous Recommendation Sessions")
        if profile.recommendation_sessions:
            st.dataframe(pd.DataFrame(profile.recommendation_sessions), use_container_width=True, hide_index=True)
        else:
            st.caption("No previous recommendation sessions for this patient.")
