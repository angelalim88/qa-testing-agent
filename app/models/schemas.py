from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


StatusType = Literal["PASS", "FAIL", "SKIPPED"]
PriorityType = Literal["High", "Medium", "Low"]
SeverityType = Literal["Critical", "High", "Medium", "Low"]


class DiscoveredPage(BaseModel):
    url: str
    title: str
    page_type: str
    route_role: str = "content"
    buttons: list[str] = Field(default_factory=list)
    forms: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    product_links: list[str] = Field(default_factory=list)
    component_hints: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SiteMap(BaseModel):
    root_url: str
    domain: str
    pages: list[DiscoveredPage] = Field(default_factory=list)
    navigation_labels: list[str] = Field(default_factory=list)
    product_pages: list[str] = Field(default_factory=list)
    commerce_pages: list[str] = Field(default_factory=list)
    cart_entry_pages: list[str] = Field(default_factory=list)
    forms_detected: list[str] = Field(default_factory=list)
    skipped_targets: list[str] = Field(default_factory=list)
    discovery_notes: list[str] = Field(default_factory=list)


class TestCase(BaseModel):
    test_case_id: str
    key: str
    title: str
    description: str
    expected_result: str
    priority: PriorityType
    category: str
    steps: list[str] = Field(default_factory=list)


class TestResult(BaseModel):
    test_case_id: str
    status: StatusType
    executed_url: str | None = None
    details: str
    error_message: str | None = None
    screenshot_path: str | None = None


class Finding(BaseModel):
    test_case_id: str
    summary: str
    evidence: str
    severity: SeverityType


class BugReport(BaseModel):
    test_case_id: str
    title: str
    severity: SeverityType
    steps_to_reproduce: list[str] = Field(default_factory=list)
    expected_result: str
    actual_result: str
    suggested_fix: str
    screenshot_path: str | None = None


class SummaryMetrics(BaseModel):
    pages_scanned: int
    tests_executed: int
    passed: int
    failed: int
    skipped: int
    critical: int
    high: int
    medium: int
    low: int


class AnalysisRun(BaseModel):
    analysis_id: int | None = None
    website_url: str
    created_at: datetime
    site_map: SiteMap
    test_cases: list[TestCase]
    execution_results: list[TestResult]
    findings: list[Finding]
    bug_reports: list[BugReport]
    summary_metrics: SummaryMetrics
    skipped_actions: list[str] = Field(default_factory=list)
    pdf_path: str | None = None


class AnalysisRequest(BaseModel):
    website_url: str


class ExportPdfResponse(BaseModel):
    analysis_id: int
    pdf_path: str
    download_url: str


class HistoryItem(BaseModel):
    analysis_id: int
    website_url: str
    created_at: datetime
    summary_metrics: SummaryMetrics
    pdf_path: str | None = None
