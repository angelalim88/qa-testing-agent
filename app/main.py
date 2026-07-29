from __future__ import annotations

from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.config import settings
from app.agents.bug_report_agent import BugReportAgent
from app.agents.discovery_agent import DiscoveryAgent
from app.agents.report_agent import ReportAgent
from app.agents.test_case_agent import TestCaseAgent
from app.database.sqlite_service import SQLiteService
from app.models.schemas import AnalysisRequest, AnalysisRun, ExportPdfResponse, HistoryItem
from app.services.llm_service import LLMService
from app.services.playwright_service import PlaywrightService
from app.services.report_service import ReportService


app = FastAPI(title="QA Testing Agent API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

database = SQLiteService()
llm_service = LLMService()
playwright_service = PlaywrightService(llm_service)
discovery_agent = DiscoveryAgent(playwright_service)
test_case_agent = TestCaseAgent(llm_service)
report_agent = ReportAgent()
bug_report_agent = BugReportAgent(llm_service)
report_service = ReportService()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/analyze", response_model=AnalysisRun)
async def analyze_website(payload: AnalysisRequest) -> AnalysisRun:
    website_url = _normalize_input_url(payload.website_url)
    site_map, discovery_skips = await discovery_agent.run(website_url)
    test_cases = await test_case_agent.run(site_map)
    run_slug = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    execution_results, execution_skips = await playwright_service.execute_test_cases(website_url, site_map, test_cases, run_slug)
    findings = report_agent.build_findings(execution_results, test_cases)
    bug_reports = await bug_report_agent.run(findings, execution_results, test_cases)

    analysis = AnalysisRun(
        website_url=website_url,
        created_at=datetime.utcnow(),
        site_map=site_map,
        test_cases=test_cases,
        execution_results=execution_results,
        findings=findings,
        bug_reports=bug_reports,
        summary_metrics=report_agent.build_summary(site_map, execution_results, bug_reports),
        skipped_actions=discovery_skips + execution_skips,
    )
    saved = database.save_analysis(analysis)
    return saved


@app.get("/api/history", response_model=list[HistoryItem])
async def history() -> list[HistoryItem]:
    return database.list_history()


@app.get("/api/history/{analysis_id}", response_model=AnalysisRun)
async def history_detail(analysis_id: int) -> AnalysisRun:
    analysis = database.get_analysis(analysis_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    return analysis


@app.post("/api/history/{analysis_id}/export-pdf", response_model=ExportPdfResponse)
async def export_pdf(analysis_id: int) -> ExportPdfResponse:
    analysis = database.get_analysis(analysis_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail="Analysis not found")
    pdf_path = report_service.generate_pdf(analysis)
    database.update_pdf_path(analysis_id, pdf_path)
    return ExportPdfResponse(
        analysis_id=analysis_id,
        pdf_path=pdf_path,
        download_url=f"/api/reports/{Path(pdf_path).name}",
    )


@app.get("/api/reports/{filename}")
async def download_report(filename: str):
    report_path = settings.reports_dir / filename
    if not report_path.exists():
        raise HTTPException(status_code=404, detail="Report not found")
    return FileResponse(str(report_path), media_type="application/pdf", filename=filename)


@app.get("/api/screenshots/{filename}")
async def get_screenshot(filename: str):
    screenshot_path = settings.screenshot_dir / filename
    if not screenshot_path.exists():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(str(screenshot_path))


def _normalize_input_url(raw_url: str) -> str:
    raw_url = raw_url.strip()
    if not raw_url:
        raise HTTPException(status_code=400, detail="Website URL is required")
    if not raw_url.startswith(("http://", "https://")):
        raw_url = f"https://{raw_url}"
    parsed = urlparse(raw_url)
    if not parsed.netloc:
        raise HTTPException(status_code=400, detail="Invalid website URL")
    return raw_url
