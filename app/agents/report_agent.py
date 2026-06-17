from __future__ import annotations

from collections import Counter

from app.models.schemas import BugReport, Finding, SiteMap, SummaryMetrics, TestCase, TestResult


class ReportAgent:
    def build_findings(self, test_results: list[TestResult], test_cases: list[TestCase]) -> list[Finding]:
        case_lookup = {case.test_case_id: case for case in test_cases}
        findings: list[Finding] = []
        for result in test_results:
            if result.status != "FAIL":
                continue
            case = case_lookup[result.test_case_id]
            severity = self._severity_for_case(case)
            evidence = result.error_message or result.details
            findings.append(
                Finding(
                    test_case_id=result.test_case_id,
                    summary=f"{case.title}: {result.details}",
                    evidence=evidence,
                    severity=severity,
                )
            )
        return findings

    def build_summary(
        self,
        site_map: SiteMap,
        execution_results: list[TestResult],
        bug_reports: list[BugReport],
    ) -> SummaryMetrics:
        status_counts = Counter(result.status for result in execution_results)
        severity_counts = Counter(report.severity for report in bug_reports)
        return SummaryMetrics(
            pages_scanned=len(site_map.pages),
            tests_executed=len(execution_results),
            passed=status_counts.get("PASS", 0),
            failed=status_counts.get("FAIL", 0),
            skipped=status_counts.get("SKIPPED", 0),
            critical=severity_counts.get("Critical", 0),
            high=severity_counts.get("High", 0),
            medium=severity_counts.get("Medium", 0),
            low=severity_counts.get("Low", 0),
        )

    def _severity_for_case(self, test_case: TestCase):
        if test_case.priority == "High":
            return "High"
        if test_case.category in {"Cart", "Forms"}:
            return "Medium"
        return "Low"
