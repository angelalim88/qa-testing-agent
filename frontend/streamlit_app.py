from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import requests
import streamlit as st


API_BASE_URL = os.getenv("QA_AGENT_API_BASE_URL", "http://127.0.0.1:8015")


st.set_page_config(page_title="QA Testing Agent", page_icon="🧪", layout="wide")

st.title("QA Testing Agent")
st.caption("AI-assisted website discovery, safe UI testing, bug reporting, and PDF-ready QA summaries.")

page = st.sidebar.radio("Page", ["New Analysis", "History"])


def api_get(path: str):
    response = requests.get(f"{API_BASE_URL}{path}", timeout=120)
    response.raise_for_status()
    return response.json()


def api_post(path: str, payload: dict | None = None):
    response = requests.post(f"{API_BASE_URL}{path}", json=payload, timeout=600)
    response.raise_for_status()
    return response.json()


def render_metrics(summary: dict) -> None:
    cols = st.columns(4)
    cols[0].metric("Pages Scanned", summary["pages_scanned"])
    cols[1].metric("Tests Executed", summary["tests_executed"])
    cols[2].metric("Passed", summary["passed"])
    cols[3].metric("Failed", summary["failed"])
    cols = st.columns(4)
    cols[0].metric("Skipped", summary["skipped"])
    cols[1].metric("Critical", summary["critical"])
    cols[2].metric("High", summary["high"])
    cols[3].metric("Medium / Low", f'{summary["medium"]} / {summary["low"]}')


def render_analysis(analysis: dict) -> None:
    st.subheader("Site Overview")
    st.write(f"**Website:** {analysis['website_url']}")
    st.write(f"**Analyzed At:** {analysis['created_at']}")
    render_metrics(analysis["summary_metrics"])

    st.subheader("Discovered Pages")
    pages_df = pd.DataFrame(
        [
            {
                "Title": page["title"],
                "Type": page["page_type"],
                "URL": page["url"],
                "Buttons": ", ".join(page["buttons"][:4]),
                "Forms": ", ".join(page["forms"][:3]),
            }
            for page in analysis["site_map"]["pages"]
        ]
    )
    if not pages_df.empty:
        st.dataframe(pages_df, use_container_width=True)
    else:
        st.info("No pages were discovered.")

    st.subheader("Generated Test Cases")
    cases_df = pd.DataFrame(
        [
            {
                "ID": case["test_case_id"],
                "Title": case["title"],
                "Category": case["category"],
                "Priority": case["priority"],
                "Expected Result": case["expected_result"],
            }
            for case in analysis["test_cases"]
        ]
    )
    st.dataframe(cases_df, use_container_width=True)

    st.subheader("Execution Results")
    results_df = pd.DataFrame(
        [
            {
                "ID": result["test_case_id"],
                "Status": result["status"],
                "Executed URL": result["executed_url"],
                "Details": result["details"],
            }
            for result in analysis["execution_results"]
        ]
    )
    st.dataframe(results_df, use_container_width=True)

    st.subheader("Findings")
    if analysis["findings"]:
        for finding in analysis["findings"]:
            st.warning(f"[{finding['severity']}] {finding['summary']}")
            st.caption(finding["evidence"])
    else:
        st.success("No failed test findings in this run.")

    st.subheader("Bug Reports")
    if analysis["bug_reports"]:
        for bug in analysis["bug_reports"]:
            with st.expander(f"{bug['severity']} - {bug['title']}"):
                st.write("**Expected Result**")
                st.write(bug["expected_result"])
                st.write("**Actual Result**")
                st.write(bug["actual_result"])
                st.write("**Suggested Fix**")
                st.write(bug["suggested_fix"])
                st.write("**Steps To Reproduce**")
                for step in bug["steps_to_reproduce"]:
                    st.write(f"- {step}")
    else:
        st.info("No bug reports generated.")

    st.subheader("Safety Policy Actions Skipped")
    if analysis["skipped_actions"]:
        for item in analysis["skipped_actions"]:
            st.write(f"- {item}")
    else:
        st.write("No actions were skipped.")

    st.subheader("Screenshots")
    screenshots = [result["screenshot_path"] for result in analysis["execution_results"] if result.get("screenshot_path")]
    if screenshots:
        shot_cols = st.columns(2)
        for idx, screenshot_path in enumerate(screenshots):
            filename = Path(screenshot_path).name
            with shot_cols[idx % 2]:
                st.image(f"{API_BASE_URL}/api/screenshots/{filename}", caption=filename, use_column_width=True)
    else:
        st.info("No failure screenshots captured.")

    if analysis.get("analysis_id"):
        if st.button("Export PDF Report", key=f"export_{analysis['analysis_id']}"):
            export_data = api_post(f"/api/history/{analysis['analysis_id']}/export-pdf")
            st.success(f"PDF generated: {export_data['pdf_path']}")
            st.markdown(f"[Download PDF]({API_BASE_URL}{export_data['download_url']})")


if page == "New Analysis":
    website_url = st.text_input("Website URL", placeholder="https://bkdelivery.co.id")
    if st.button("Start QA Analysis", type="primary"):
        if not website_url.strip():
            st.error("Please enter a website URL.")
        else:
            with st.spinner("Running discovery, generating test cases, executing tests, and compiling findings..."):
                try:
                    analysis = api_post("/api/analyze", {"website_url": website_url})
                    st.session_state["latest_analysis"] = analysis
                except requests.RequestException as exc:
                    st.error(f"Failed to run analysis. {exc}")

    latest_analysis = st.session_state.get("latest_analysis")
    if latest_analysis:
        render_analysis(latest_analysis)

else:
    st.subheader("Analysis History")
    try:
        history_items = api_get("/api/history")
    except requests.RequestException as exc:
        st.error(f"Failed to load history. {exc}")
        history_items = []

    if not history_items:
        st.info("No analysis history yet.")
    else:
        history_lookup = {item["analysis_id"]: item for item in history_items}
        history_df = pd.DataFrame(
            [
                {
                    "Analysis ID": item["analysis_id"],
                    "Website URL": item["website_url"],
                    "Created At": item["created_at"],
                    "Pages": item["summary_metrics"]["pages_scanned"],
                    "Tests": item["summary_metrics"]["tests_executed"],
                    "Passed": item["summary_metrics"]["passed"],
                    "Failed": item["summary_metrics"]["failed"],
                }
                for item in history_items
            ]
        )
        st.dataframe(history_df, use_container_width=True)
        selected = st.selectbox(
            "Open Analysis",
            options=list(history_lookup.keys()),
            format_func=lambda analysis_id: f"#{analysis_id} - {history_lookup[analysis_id]['website_url']}",
        )
        if st.button("Load Selected Analysis"):
            try:
                st.session_state["history_analysis"] = api_get(f"/api/history/{selected}")
            except requests.RequestException as exc:
                st.error(f"Failed to load analysis detail. {exc}")
        history_analysis = st.session_state.get("history_analysis")
        if history_analysis:
            render_analysis(history_analysis)
