"""Module 7: Clinical Review & Professional Sign-Off Queue."""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from modules.authentication import has_permission
from modules.clinical_workflow import TERMINAL_DECISIONS
from ui.components import outcome_badge, render_clinical_banners, require_any_permission, require_auth
from ui.context import get_app_container
from utils.validators import ReviewDecision

st.set_page_config(page_title="Clinical Review — AI Suspension Recommender", page_icon="✅", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(container, actor, ("review:read",), "Clinical Review")

st.title("Clinical Review & Approval Workflow")
render_clinical_banners(container)

can_decide = has_permission(actor.role, "review:decide")
status_filter = st.selectbox(
    "Filter Sessions by Status",
    [
        "All",
        ReviewDecision.PENDING_REVIEW.value,
        ReviewDecision.REQUIRES_MORE_INFO.value,
        ReviewDecision.APPROVED.value,
        ReviewDecision.REJECTED.value,
    ],
)

sessions = container.workflow.list_sessions(
    actor,
    status_filter=None if status_filter == "All" else status_filter,
    limit=100,
)
if not sessions:
    st.info("No recommendation sessions found for the selected filter.")
    st.stop()

s_map = {
    f"{s.session_code} | {s.indication_input} | [{s.overall_status}]": s.id for s in sessions
}
chosen_label = st.selectbox("Select Session to Review", list(s_map.keys()))
detail = container.workflow.get_session_detail(s_map[chosen_label], actor)
rec_s = detail.session

c1, c2, c3, c4 = st.columns(4)
c1.metric("Session Code", rec_s.session_code)
c2.metric("Current Status", rec_s.overall_status)
c3.metric("Safety Alerts", "Yes" if rec_s.has_safety_alerts else "No")
c4.metric("Demo Data", "Yes" if rec_s.has_demo_data else "No")

with st.expander("Input Snapshot (Reproducibility Record)"):
    st.json(detail.input_snapshot)

st.subheader("Ranked Candidates")
if detail.ranked_results:
    for r in detail.ranked_results:
        exp = json.loads(r.explanation_json or "{}")
        label = (
            f"#{r.rank_position} | {r.product.generic_name} ({r.product.product_code}) — "
            f"{outcome_badge(r.eligibility_status)} | Score: {r.total_score if r.total_score is not None else 'N/A'}"
        )
        with st.expander(label):
            st.write("**Allergy:**", outcome_badge(r.allergy_outcome))
            st.write("**Contraindications:**", outcome_badge(r.contraindication_outcome))
            st.write("**Interactions:**", outcome_badge(r.interaction_summary_outcome))
            st.write("**Summary:**", exp.get("summary_text", "—"))
            if exp.get("safety_concerns"):
                st.error("Concerns: " + " | ".join(exp["safety_concerns"]))
            if exp.get("unavailable_data"):
                st.warning("Unavailable Data: " + " | ".join(exp["unavailable_data"]))
else:
    st.info("No eligible/flagged candidates in this session.")

if detail.excluded_results:
    st.subheader("⛔ Safety-Excluded Candidates (Cannot Be Approved)")
    for ex in detail.excluded_results:
        exp = json.loads(ex.explanation_json or "{}")
        with st.expander(f"EXCLUDED — {ex.product.generic_name} ({ex.product.product_code})"):
            st.error(exp.get("summary_text", "Excluded by Hard Safety Gate."))

st.divider()
st.subheader("Recorded Review Decisions")
if detail.reviews:
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Reviewed At": rev.reviewed_at.strftime("%Y-%m-%d %H:%M UTC"),
                    "Reviewer ID": rev.reviewer_id,
                    "Decision": rev.decision,
                    "Selected Product ID": rev.selected_product_id or "—",
                    "Rationale": rev.rationale,
                }
                for rev in detail.reviews
            ]
        ),
        use_container_width=True,
        hide_index=True,
    )
else:
    st.caption("No professional review decision recorded yet.")

if rec_s.overall_status in TERMINAL_DECISIONS:
    st.info("This session has reached a terminal decision and is locked against modification.")
elif not can_decide:
    st.warning("Only authenticated Pharmacists or Physicians can submit final clinical decisions.")
else:
    st.subheader("Submit Professional Review Decision")
    selectable = {"None / No Product Selected": None}
    for r in detail.ranked_results:
        selectable[f"#{r.rank_position} {r.product.generic_name} ({r.product.product_code})"] = r.product_id

    with st.form("submit_review_form"):
        decision = st.selectbox(
            "Decision *",
            [
                ReviewDecision.APPROVED.value,
                ReviewDecision.REJECTED.value,
                ReviewDecision.REQUIRES_MORE_INFO.value,
            ],
        )
        sel_prod_label = st.selectbox("Selected Product (optional, non-excluded only)", list(selectable.keys()))
        rationale = st.text_area("Clinical Rationale (mandatory, min 10 characters) *")
        if st.form_submit_button("Submit Immutable Review Decision", type="primary"):
            try:
                container.workflow.submit_clinical_review(
                    session_id=rec_s.id,
                    decision=ReviewDecision(decision),
                    rationale=rationale,
                    actor=actor,
                    selected_product_id=selectable[sel_prod_label],
                )
                st.success("Clinical review decision saved and audited.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
