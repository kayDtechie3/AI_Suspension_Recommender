"""AI Suspension Recommender — Streamlit Entry Point (Home / Authentication)."""

from __future__ import annotations

import streamlit as st
from pydantic import ValidationError

from modules.authentication import AuthenticationError
from ui.components import SESSION_TOKEN_KEY, render_clinical_banners, render_sidebar_session
from ui.context import get_app_container
from utils.validators import UserCreateSchema, UserRole

st.set_page_config(
    page_title="AI Suspension Recommender — CDSS",
    page_icon="💊",
    layout="wide",
    initial_sidebar_state="expanded",
)

container = get_app_container()
render_sidebar_session(container)

st.title("AI Suspension Recommender")
st.subheader("Explainable Pharmaceutical Suspension Clinical Decision Support System")
render_clinical_banners(container)

if container.encryptor.is_ephemeral:
    st.caption(
        "Note: No APP_ENCRYPTION_KEY is set. An ephemeral development encryption key is "
        "active for this process; configure APP_ENCRYPTION_KEY in `.env` or Streamlit "
        "secrets before saving persistent records."
    )

# Authenticated landing view.
token = st.session_state.get(SESSION_TOKEN_KEY)
if token:
    try:
        ctx = container.auth.validate_session(token)
        st.success(f"Signed in as **{ctx.full_name}** (`{ctx.role.value}`).")
        st.markdown(
            """
            Use the sidebar navigation to open any authorized module:
            1. **Dashboard** — Live database KPIs and interactive Plotly charts.
            2. **Patient Management** — Encrypted profiles, allergies, conditions, and medications.
            3. **Pharmaceutical Database** — Search, compare, verify, and CSV-import suspensions.
            4. **Suspension Recommendation** — 12-step safety-gated evaluation engine.
            5. **Allergy Checker** — Standalone 4-state allergy and excipient screener.
            6. **Interaction Checker** — Canonical drug-interaction screening with coverage-gap warnings.
            7. **Clinical Review** — Immutable professional sign-off queue.
            8. **Reports** — 7 governed CSV/PDF reports with data minimization.
            9. **Audit Logs** — Append-only system and security audit trail.
            10. **AI Assistant** — Guarded terminology and verified-record reference lookup.
            11. **Settings** — User administration, ranking weights, and system health.
            """
        )
        st.stop()
    except AuthenticationError:
        st.session_state.pop(SESSION_TOKEN_KEY, None)

# First-run administrator bootstrap (automatically locks once any account exists).
if container.auth.user_count() == 0:
    st.markdown("### First-Run Administrator Setup")
    st.info(
        "No user accounts exist yet. Create the initial Administrator account to "
        "unlock the application. This form disables itself automatically once saved."
    )
    with st.form("bootstrap_admin_form"):
        col1, col2 = st.columns(2)
        with col1:
            username = st.text_input("Username", placeholder="admin")
            full_name = st.text_input("Full Name", placeholder="Dr. Lead Admin")
        with col2:
            email = st.text_input("Email", placeholder="admin@institution.org")
            license_no = st.text_input("License / Staff ID (optional)")
        password = st.text_input("Password (min 10 chars, upper/lower/digit/symbol)", type="password")
        confirm = st.text_input("Confirm Password", type="password")
        submitted = st.form_submit_button("Create Administrator Account", type="primary")

    if submitted:
        if password != confirm:
            st.error("Passwords do not match.")
        else:
            try:
                payload = UserCreateSchema(
                    username=username,
                    email=email,
                    full_name=full_name,
                    role=UserRole.ADMIN,
                    password=password,
                    license_number=license_no or None,
                )
                container.auth.bootstrap_first_admin(payload)
                session_ctx = container.auth.authenticate(payload.username, password)
                st.session_state[SESSION_TOKEN_KEY] = session_ctx.token
                st.success("Administrator account created and signed in.")
                st.rerun()
            except (ValidationError, Exception) as exc:
                st.error(str(exc))
else:
    st.markdown("### Sign In")
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign In", type="primary")

    if submitted:
        try:
            ctx = container.auth.authenticate(username, password)
            st.session_state[SESSION_TOKEN_KEY] = ctx.token
            st.rerun()
        except Exception as exc:
            st.error(str(exc))
