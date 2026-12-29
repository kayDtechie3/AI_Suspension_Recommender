"""Module 1: Live Healthcare Analytics Dashboard."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from ui.components import render_clinical_banners, require_any_permission, require_auth
from ui.context import get_app_container

st.set_page_config(page_title="Dashboard — AI Suspension Recommender", page_icon="📊", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(container, actor, ("dashboard:read", "dashboard:read_limited"), "Dashboard")

st.title("Clinical Analytics Dashboard")
render_clinical_banners(container)

snap = container.dashboard.build_snapshot()

# KPI Row 1
c1, c2, c3, c4 = st.columns(4)
c1.metric("Registered Patients", snap.total_patients)
c2.metric("Pharmaceutical Products", snap.total_products, f"{snap.active_products} active")
c3.metric("Recommendation Sessions", snap.total_sessions)
c4.metric("Safety Alert Sessions", snap.safety_alert_sessions)

# KPI Row 2
c5, c6, c7, c8 = st.columns(4)
c5.metric("Completed Reviews", snap.completed_reviews)
c6.metric("Pending Reviews", snap.pending_reviews)
c7.metric("Demo Products Tagged", snap.demo_products)
c8.metric("Active Algorithm", container.settings.algorithm_version)

st.divider()

col_left, col_right = st.columns(2)
with col_left:
    st.subheader("Product Category Distribution")
    if snap.category_distribution:
        df_cat = pd.DataFrame(snap.category_distribution)
        fig = px.bar(
            df_cat,
            x="category",
            y="count",
            color_discrete_sequence=["#0B5F7A"],
            labels={"category": "Category", "count": "Products"},
        )
        fig.update_layout(margin=dict(t=20, b=20, l=20, r=20), height=320)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No pharmaceutical products registered yet.")

with col_right:
    st.subheader("Recommendation Review Status")
    if snap.review_status_distribution:
        df_st = pd.DataFrame(snap.review_status_distribution)
        fig = px.pie(
            df_st,
            names="status",
            values="count",
            hole=0.45,
            color_discrete_sequence=px.colors.qualitative.Safe,
        )
        fig.update_layout(margin=dict(t=20, b=20, l=20, r=20), height=320)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No recommendation sessions recorded yet.")

col_b1, col_b2 = st.columns(2)
with col_b1:
    st.subheader("Patient Registration Trend")
    if snap.patient_registration_trend:
        df_pat = pd.DataFrame(snap.patient_registration_trend)
        fig = px.line(
            df_pat,
            x="date",
            y="count",
            markers=True,
            color_discrete_sequence=["#1679AB"],
            labels={"date": "Registration Date", "count": "Patients"},
        )
        fig.update_layout(margin=dict(t=20, b=20, l=20, r=20), height=300)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No patient registration trend data available yet.")

with col_b2:
    st.subheader("Allergy Screening Outcomes")
    if snap.allergy_outcome_distribution:
        df_alg = pd.DataFrame(snap.allergy_outcome_distribution)
        fig = px.bar(
            df_alg,
            x="outcome",
            y="count",
            color_discrete_sequence=["#2E86AB"],
            labels={"outcome": "Outcome", "count": "Screenings"},
        )
        fig.update_layout(margin=dict(t=20, b=20, l=20, r=20), height=300)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No allergy screenings recorded yet.")

st.subheader("Recent Application Activities")
if snap.recent_activities:
    st.dataframe(pd.DataFrame(snap.recent_activities), use_container_width=True, hide_index=True)
else:
    st.info("No audit activities recorded yet.")
