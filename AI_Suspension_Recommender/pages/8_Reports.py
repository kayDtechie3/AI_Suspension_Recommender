"""Module 9: Governed Reports & Secure CSV/PDF Exports."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.report_generator import REPORT_TITLES
from ui.components import render_clinical_banners, require_auth
from ui.context import get_app_container

st.set_page_config(page_title="Reports — AI Suspension Recommender", page_icon="📄", layout="wide")

container = get_app_container()
actor = require_auth(container)

st.title("Reports & Authorized Exports")
render_clinical_banners(container)

report_key = st.selectbox(
    "Select Report Type",
    list(REPORT_TITLES.keys()),
    format_func=lambda k: REPORT_TITLES[k],
)
max_rows = st.slider("Maximum Rows", min_value=25, max_value=1000, value=250, step=25)

if st.button("Generate Report", type="primary"):
    try:
        report = container.reports.generate(report_key, actor, limit=max_rows)
        st.session_state["last_generated_report"] = report
    except Exception as exc:
        st.error(str(exc))

report = st.session_state.get("last_generated_report")
if report and report.report_key == report_key:
    st.subheader(report.title)
    st.caption(
        f"Generated: {report.generated_at.strftime('%Y-%m-%d %H:%M UTC')} | "
        f"Rows: {len(report.rows)} | {report.classification_note}"
    )
    if report.rows:
        st.dataframe(pd.DataFrame(report.rows), use_container_width=True, hide_index=True)
    else:
        st.info("No records found for this report.")

    c1, c2 = st.columns(2)
    with c1:
        csv_bytes = container.reports.export_csv_bytes(report, actor)
        st.download_button(
            label="Download CSV (Formula-Safe)",
            data=csv_bytes,
            file_name=f"{report.report_key}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with c2:
        pdf_bytes = container.reports.export_pdf_bytes(report, actor)
        st.download_button(
            label="Download PDF (ReportLab)",
            data=pdf_bytes,
            file_name=f"{report.report_key}.pdf",
            mime="application/pdf",
            use_container_width=True,
        )
