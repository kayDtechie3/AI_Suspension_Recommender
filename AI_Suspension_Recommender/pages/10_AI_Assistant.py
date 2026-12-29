"""Module 10: Optional Guarded AI Pharmaceutical Assistant."""

from __future__ import annotations

import streamlit as st

from ui.components import render_clinical_banners, require_any_permission, require_auth
from ui.context import get_app_container

st.set_page_config(page_title="AI Assistant — AI Suspension Recommender", page_icon="🤖", layout="wide")

container = get_app_container()
actor = require_auth(container)
require_any_permission(container, actor, ("ai_assistant:use",), "AI Pharmaceutical Assistant")

st.title("AI Pharmaceutical Assistant (Reference-Grounded)")
render_clinical_banners(container)
st.caption(
    "Operating in deterministic local reference mode. Explains pharmaceutical suspension "
    "terminology, schema fields, and stored product records with source citations. "
    "Refuses diagnosis, prescribing, and patient-specific dosing requests."
)

if "assistant_history" not in st.session_state:
    st.session_state["assistant_history"] = []

question = st.text_input(
    "Ask a pharmaceutical terminology or product-record question",
    placeholder="e.g., What is an excipient? or Summarize DEMO-SUSP-002",
)
if st.button("Ask Assistant", type="primary") and question.strip():
    response = container.assistant.ask(question, actor)
    st.session_state["assistant_history"].append(
        {"question": question.strip(), "response": response}
    )

for item in reversed(st.session_state["assistant_history"]):
    resp = item["response"]
    with st.container(border=True):
        st.markdown(f"**Q:** {item['question']}")
        st.caption(f"Category: `{resp.category}` | Mode: `{resp.mode}`")
        st.markdown(resp.answer)
        if resp.sources:
            st.caption("Sources: " + " | ".join(resp.sources))
