"""Reusable Streamlit UI helpers, banners, badges, and RBAC page guards."""

from __future__ import annotations

from typing import Sequence

import streamlit as st

from config.settings import CLINICAL_DISCLAIMER, DEMO_DATA_WARNING
from modules.authentication import AuthenticationError, SessionContext, has_permission
from ui.context import AppContainer

SESSION_TOKEN_KEY = "auth_session_token"


def render_clinical_banners(container: AppContainer) -> None:
    """Display persistent clinical boundary and demo-data notices."""
    st.info(CLINICAL_DISCLAIMER, icon="🩺")
    if container.settings.enable_demo_data_banner and container.products.has_demo_products():
        st.warning(DEMO_DATA_WARNING, icon="⚠️")


def render_sidebar_session(container: AppContainer) -> None:
    """Render authenticated user info and logout button in the sidebar."""
    token = st.session_state.get(SESSION_TOKEN_KEY)
    st.sidebar.markdown("### AI Suspension Recommender")
    st.sidebar.caption("Clinical Decision Support System")
    st.sidebar.divider()
    if not token:
        st.sidebar.caption("Not signed in.")
        return
    try:
        ctx = container.auth.validate_session(token)
        st.sidebar.markdown(f"**{ctx.full_name}**")
        st.sidebar.caption(f"Role: `{ctx.role.value}`")
        if st.sidebar.button("Sign out", use_container_width=True):
            container.auth.logout(token)
            st.session_state.pop(SESSION_TOKEN_KEY, None)
            st.rerun()
    except AuthenticationError:
        st.session_state.pop(SESSION_TOKEN_KEY, None)
        st.sidebar.caption("Session expired. Please sign in.")


def require_auth(container: AppContainer) -> SessionContext:
    """Validate session token from st.session_state or halt the page cleanly."""
    render_sidebar_session(container)
    token = st.session_state.get(SESSION_TOKEN_KEY)
    if not token:
        st.warning("Please sign in from the **Home / Sign In** page to access this module.")
        st.stop()
    try:
        return container.auth.validate_session(token)
    except AuthenticationError as exc:
        st.session_state.pop(SESSION_TOKEN_KEY, None)
        st.error(str(exc))
        st.stop()


def require_any_permission(
    container: AppContainer,
    actor: SessionContext,
    permissions: Sequence[str],
    module_label: str,
) -> None:
    """Stop page rendering with clear notice if actor lacks required RBAC access."""
    if not any(has_permission(actor.role, perm) for perm in permissions):
        container.audit.log(
            action_type="UNAUTHORIZED_PAGE_ACCESS",
            actor_user_id=actor.user_id,
            actor_role=actor.role.value,
            entity_type="streamlit_page",
            entity_id=module_label,
            metadata={"required_any": list(permissions)},
        )
        st.error(
            f"Access denied: your role (`{actor.role.value}`) does not have permission "
            f"to access **{module_label}**."
        )
        st.stop()


def outcome_badge(outcome: str) -> str:
    """Return an explicit icon + text badge (never color-alone) for safety states."""
    mapping = {
        "CONFIRMED_INGREDIENT_MATCH": "⛔ CONFIRMED INGREDIENT MATCH",
        "ABSOLUTE_CONTRAINDICATION": "⛔ ABSOLUTE CONTRAINDICATION",
        "EXCLUDED": "⛔ EXCLUDED (Safety Gate)",
        "POTENTIAL_INGREDIENT_MATCH": "⚠️ POTENTIAL INGREDIENT MATCH",
        "RELATIVE_CONTRAINDICATION": "⚠️ RELATIVE CONTRAINDICATION",
        "INTERACTION_FOUND": "⚠️ INTERACTION FOUND",
        "FLAGGED": "⚠️ FLAGGED (Review Required)",
        "INFORMATION_UNAVAILABLE": "❓ INFORMATION UNAVAILABLE",
        "INTERACTION_DATA_INSUFFICIENT": "❓ INTERACTION DATA INSUFFICIENT",
        "NO_DOCUMENTED_MATCH": "✅ NO DOCUMENTED MATCH",
        "NO_DOCUMENTED_CONTRAINDICATION": "✅ NO DOCUMENTED CONTRAINDICATION",
        "NO_RECORDED_INTERACTION_DB_CHECKED": "✅ NO RECORDED INTERACTION (DB Checked)",
        "ELIGIBLE": "✅ ELIGIBLE (Pending Review)",
    }
    return mapping.get(outcome, outcome)


def verification_badge(status: str) -> str:
    """Explicit label for product verification provenance."""
    mapping = {
        "verified": "✅ VERIFIED",
        "unverified": "⚠️ UNVERIFIED",
        "demo": "🧪 DEMO — NOT FOR CLINICAL USE",
    }
    return mapping.get(status.lower(), status.upper())
