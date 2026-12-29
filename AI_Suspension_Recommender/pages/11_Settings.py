"""Module 11: Administrator Settings, User Management & System Governance."""

from __future__ import annotations

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from ui.components import render_clinical_banners, require_any_permission, require_auth
from ui.context import get_app_container
from utils.validators import UserCreateSchema, UserRole

st.set_page_config(page_title="Settings — AI Suspension Recommender", page_icon="⚙️", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(container, actor, ("settings:manage", "users:manage"), "Settings")

st.title("System Settings & Administration")
render_clinical_banners(container)

tab_users, tab_weights, tab_health = st.tabs(
    ["User Management", "Ranking Weights & Clinical Governance", "Environment Health"]
)

with tab_users:
    st.subheader("Create User Account")
    with st.form("create_user_form"):
        c1, c2 = st.columns(2)
        with c1:
            username = st.text_input("Username *")
            full_name = st.text_input("Full Name *")
            role = st.selectbox("Role *", [r.value for r in UserRole])
        with c2:
            email = st.text_input("Email *")
            license_no = st.text_input("Professional License ID (optional, encrypted)")
            password = st.text_input("Temporary Password *", type="password")
        if st.form_submit_button("Create User", type="primary"):
            try:
                container.auth.create_user(
                    UserCreateSchema(
                        username=username,
                        email=email,
                        full_name=full_name,
                        role=UserRole(role),
                        password=password,
                        license_number=license_no or None,
                    ),
                    actor=actor,
                )
                st.success(f"Created account `{username}` with role `{role}`.")
            except (ValidationError, Exception) as exc:
                st.error(str(exc))

with tab_weights:
    st.subheader("Active Recommendation Weight Profile")
    st.write("Profile Version:", f"`{container.settings.weight_profile_version}`")
    st.write(
        "Clinically Validated:",
        "✅ Yes" if container.settings.weights_clinically_validated else "⚠️ No (development baseline only)",
    )
    weight_df = pd.DataFrame(
        [{"Criterion": k, "Weight": v} for k, v in container.settings.ranking_weights.items()]
    )
    st.dataframe(weight_df, use_container_width=True, hide_index=True)
    st.caption(
        "Production startup blocks unvalidated weights. Weights can only be modified in "
        "controlled configuration after formal clinical-expert review."
    )

with tab_health:
    health = container.db.health_check()
    c1, c2, c3 = st.columns(3)
    c1.metric("Environment", container.settings.environment)
    c2.metric("Database Dialect", str(health["dialect"]))
    c3.metric("ORM Tables", int(health["table_count"]))
    st.write("Encryption Key Status:", "⚠️ Ephemeral dev key" if container.encryptor.is_ephemeral else "✅ Configured from env/secrets")
    st.write("Session Idle Timeout (min):", container.settings.session_timeout_minutes)
    st.write("Max Failed Logins Before Lockout:", container.settings.max_failed_login_attempts)
    st.write("Data Retention Policy (days, 0 = manual archive only):", container.settings.data_retention_days)
    if container.settings.is_sqlite:
        st.warning(
            "SQLite is active. For Streamlit Community Cloud or multi-user production "
            "deployment, configure an external managed PostgreSQL DATABASE_URL in secrets."
        )
