"""Module 4: 12-Step Suspension Recommendation Runner."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.recommendation_engine import (
    FormulationConstraints,
    MissingClinicalInfoError,
    RecommendationRequest,
)
from ui.components import (
    outcome_badge,
    render_clinical_banners,
    require_any_permission,
    require_auth,
    verification_badge,
)
from ui.context import get_app_container
from utils.helpers import split_delimited_values

st.set_page_config(page_title="Suspension Recommendation — AI Suspension Recommender", page_icon="🧠", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(
    container,
    actor,
    ("recommendation:execute", "recommendation:prepare"),
    "Suspension Recommendation",
)

st.title("Intelligent Suspension Recommendation Engine")
render_clinical_banners(container)

patients = container.patients.search_patients(actor, limit=200)
if not patients:
    st.info("Register a patient in **Patient Management** before running recommendations.")
    st.stop()

with st.form("recommendation_form"):
    p_map = {f"{p.patient_code} — {p.display_label} [Allergies: {p.allergy_assessment_status}]": p.id for p in patients}
    selected_patient = st.selectbox("Select Patient *", list(p_map.keys()))
    indication = st.text_input("Verified Clinical Indication *", placeholder="e.g., fever, mild to moderate pain")

    c1, c2, c3 = st.columns(3)
    req_form = c1.text_input("Required Dosage Form (optional)", placeholder="Oral suspension")
    req_route = c2.text_input("Required Route (optional)", placeholder="Oral")
    avoid_exc = c3.text_input("Avoid Excipients (semicolon-separated)", placeholder="sucrose;sodium benzoate")

    c4, c5 = st.columns(2)
    include_demo = c4.checkbox("Include DEMO products (for development/testing)", value=True)
    halt_unknown = c5.checkbox("Halt if patient allergy status is UNKNOWN", value=False)

    submitted = st.form_submit_button("Run 12-Step Evaluation", type="primary")

if submitted:
    try:
        req = RecommendationRequest(
            patient_id=p_map[selected_patient],
            indication=indication,
            formulation_constraints=FormulationConstraints(
                dosage_form=req_form or None,
                route_of_administration=req_route or None,
                avoid_excipients=split_delimited_values(avoid_exc),
            ),
            include_demo_products=include_demo,
            require_known_allergy_status=halt_unknown,
        )
        session_id, session_code, output = container.workflow.run_recommendation_session(req, actor)
        st.success(
            f"Session `{session_code}` saved with status **Pending review**. "
            "Open **Clinical Review** for authorized professional sign-off."
        )
        for warning in output.global_warnings:
            st.warning(warning)

        st.markdown(
            f"Scanned **{output.candidates_scanned}** active products | "
            f"Indication matched: **{output.indication_matched_count}** | "
            f"Ranked: **{len(output.ranked_candidates)}** | "
            f"Safety-Excluded: **{len(output.excluded_candidates)}**"
        )

        st.subheader("Ranked Candidates (Pending Professional Review)")
        if not output.ranked_candidates:
            st.info("No eligible candidates found matching the indication and safety criteria.")
        else:
            for cand in output.ranked_candidates:
                title = (
                    f"#{cand.rank_position} | {cand.generic_name} ({cand.brand_name}) — "
                    f"{outcome_badge(cand.eligibility_status.value)} | Score: {cand.total_score:.3f}"
                )
                with st.expander(title, expanded=(cand.rank_position == 1)):
                    st.write(
                        f"**API:** {cand.api_name} | **Strength:** {cand.strength} | "
                        f"**Form:** {cand.dosage_form} | **Verification:** {verification_badge(cand.verification_status)}"
                    )
                    st.write("**Allergy:**", outcome_badge(cand.allergy_report.overall_outcome.value))
                    st.write("**Contraindications:**", outcome_badge(cand.contraindication_report.outcome))
                    st.write("**Interactions:**", outcome_badge(cand.interaction_report.summary_outcome.value))
                    st.write("**Explanation:**", cand.explanation.summary_text)
                    st.write("**Criteria Satisfied:**", "; ".join(cand.explanation.criteria_satisfied) or "—")
                    if cand.explanation.safety_concerns:
                        st.error("Safety Concerns: " + " | ".join(cand.explanation.safety_concerns))
                    if cand.explanation.unavailable_data:
                        st.warning("Data Gaps: " + " | ".join(cand.explanation.unavailable_data))
                    if cand.score_breakdown and "components" in cand.score_breakdown:
                        st.dataframe(
                            pd.DataFrame.from_dict(cand.score_breakdown["components"], orient="index"),
                            use_container_width=True,
                        )
                    st.caption("Sources: " + " | ".join(cand.explanation.evidence_references))
                    st.caption(cand.explanation.clinical_boundary_note)

        if output.excluded_candidates:
            st.subheader("⛔ Excluded by Hard Safety Gate (Not Ranked)")
            for ex in output.excluded_candidates:
                with st.expander(f"EXCLUDED — {ex.generic_name} ({ex.product_code})"):
                    st.error(ex.explanation.summary_text)
                    st.write("**Allergy:**", outcome_badge(ex.allergy_report.overall_outcome.value))
                    st.write("**Contraindications:**", outcome_badge(ex.contraindication_report.outcome))
                    st.caption("Sources: " + " | ".join(ex.explanation.evidence_references))
    except MissingClinicalInfoError as exc:
        st.error(str(exc))
    except Exception as exc:
        st.error(f"Workflow error: {exc}")
