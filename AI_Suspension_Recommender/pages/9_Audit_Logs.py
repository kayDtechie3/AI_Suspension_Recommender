"""Module 9b: Immutable Audit Trail Viewer."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.authentication import has_permission
from ui.components import render_clinical_banners, require_any_permission, require_auth
from ui.context import get_app_container

st.set_page_config(page_title="Audit Logs — AI Suspension Recommender", page_icon="📜", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(container, actor, ("audit:read_all", "audit:read_own"), "Audit Logs")

st.title("Immutable System Audit Logs")
render_clinical_banners(container)
st.caption(
    "Audit records are append-only (UPDATE/DELETE blocked by database triggers on SQLite) "
    "and automatically scrubbed of raw patient notes and credentials."
)

can_read_all = has_permission(actor.role, "audit:read_all")

c1, c2, c3 = st.columns(3)
action_filter = c1.text_input("Filter by Action Type (optional)", placeholder="LOGIN_SUCCESS")
outcome_filter = c2.selectbox("Outcome", ["All", "SUCCESS", "DENIED", "FAILURE"])
limit = c3.slider("Max Records", min_value=20, max_value=500, value=100, step=20)

logs = container.audit.list_recent(
    limit=limit,
    action_type=action_filter.strip() or None,
    actor_user_id=None if can_read_all else actor.user_id,
    outcome=None if outcome_filter == "All" else outcome_filter,
)

if logs:
    df = pd.DataFrame(
        [
            {
                "Occurred (UTC)": row.occurred_at.strftime("%Y-%m-%d %H:%M:%S") if row.occurred_at else "",
                "Actor ID": row.actor_user_id,
                "Role": row.actor_role or "SYSTEM",
                "Action": row.action_type,
                "Entity": row.entity_type or "—",
                "Entity ID": row.entity_id or "—",
                "Outcome": row.outcome,
                "Metadata (PHI-Scrubbed)": row.summary_metadata_json,
            }
            for row in logs
        ]
    )
    st.dataframe(df, use_container_width=True, hide_index=True)
else:
    st.info("No audit log entries match the current filter.")
