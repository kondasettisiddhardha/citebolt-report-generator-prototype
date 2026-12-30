from pathlib import Path

import streamlit as st

from backend import workflow

REPORTS_DIR = Path("reports")

st.set_page_config(page_title="AI Research Report Generator", page_icon="📄", layout="wide")
st.title("📄 AI Research Report Generator")

# ---------- sidebar: saved reports ----------
with st.sidebar:
    st.header("Saved reports")
    files = sorted(REPORTS_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        st.caption("No reports yet.")
    for f in files:
        if st.button(f.stem.replace("_", " ").title(), key=f.name):
            st.session_state.result = {"final": f.read_text(encoding="utf-8")}
            st.session_state.filename = f.name

# ---------- input ----------
with st.form("topic_form"):
    topic = st.text_input("Report topic", placeholder="e.g. AI-based threat detection for women's safety")
    submitted = st.form_submit_button("Generate report", type="primary")

# ---------- run the graph ----------
if submitted:
    if not topic.strip():
        st.warning("Enter a topic first.")
    else:
        st.session_state.pop("result", None)
        result = {}
        try:
            with st.status("Generating report (about 2 minutes)...", expanded=True) as status:
                written = 0
                for chunk in workflow.stream(
                    {"topic": topic.strip()},
                    config={"max_concurrency": 1},
                    stream_mode="updates",
                ):
                    for node, update in chunk.items():
                        if node == "router":
                            st.write(f"Mode: **{update['mode']}**")
                        elif node == "research":
                            st.write(f"Found {len(update['evidence'])} sources")
                        elif node == "orchestrator":
                            st.write(f"Planned {len(update['plan'].tasks)} sections")
                        elif node == "writer":
                            written += 1
                            st.write(f"Wrote section {written}")
                        if node != "writer":
                            result.update(update)
                status.update(label="Report ready", state="complete", expanded=False)

            st.session_state.result = result
            st.session_state.filename = "report.md"
        except Exception as e:
            st.error(f"Generation failed: {e}")

# ---------- show the result ----------
result = st.session_state.get("result")
if result:
    st.download_button(
        "Download Markdown",
        result["final"],
        file_name=st.session_state.filename,
        mime="text/markdown",
    )
    report_tab, plan_tab, sources_tab = st.tabs(["Report", "Plan", "Sources"])

    with report_tab:
        st.markdown(result["final"])

    with plan_tab:
        if result.get("plan"):
            for t in result["plan"].tasks:
                st.markdown(f"**{t.id}. {t.title}** ({t.target_words} words)  \n{t.brief}")
        else:
            st.caption("The plan is only available for a newly generated report.")

    with sources_tab:
        if result.get("evidence"):
            for e in result["evidence"]:
                st.markdown(f"- [{e.title}]({e.url})")
        else:
            st.caption("No sources to show.")