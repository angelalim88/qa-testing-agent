from __future__ import annotations

from app.models.schemas import BugReport, Finding, TestCase, TestResult
from app.services.llm_service import LLMService


class BugReportAgent:
    def __init__(self, llm_service: LLMService) -> None:
        self.llm_service = llm_service

    async def run(self, findings: list[Finding], test_results: list[TestResult], test_cases: list[TestCase]) -> list[BugReport]:
        case_lookup = {case.test_case_id: case for case in test_cases}
        result_lookup = {result.test_case_id: result for result in test_results}
        reports: list[BugReport] = []
        for finding in findings:
            case = case_lookup[finding.test_case_id]
            result = result_lookup[finding.test_case_id]
            fallback = BugReport(
                test_case_id=case.test_case_id,
                title=f"{case.title} failed during automated QA run",
                severity=finding.severity,
                steps_to_reproduce=case.steps,
                expected_result=case.expected_result,
                actual_result=result.details if not result.error_message else f"{result.details} Error: {result.error_message}",
                suggested_fix="Review the affected UI state, reproduce manually, and harden the page interaction or asset response involved in this flow.",
                screenshot_path=result.screenshot_path,
            )
            reports.append(await self.llm_service.generate_bug_report(finding, fallback))
        return reports
