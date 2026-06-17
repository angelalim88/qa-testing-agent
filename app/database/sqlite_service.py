from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from app.config import settings
from app.models.schemas import AnalysisRun, BugReport, HistoryItem, SummaryMetrics, TestCase, TestResult


class SQLiteService:
    def __init__(self) -> None:
        self.connection = sqlite3.connect(settings.database_path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self._create_tables()

    def _create_tables(self) -> None:
        cursor = self.connection.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS analyses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                website_url TEXT NOT NULL,
                created_at TEXT NOT NULL,
                pages_scanned INTEGER NOT NULL,
                tests_executed INTEGER NOT NULL,
                passed INTEGER NOT NULL,
                failed INTEGER NOT NULL,
                skipped INTEGER NOT NULL,
                critical_count INTEGER NOT NULL,
                high_count INTEGER NOT NULL,
                medium_count INTEGER NOT NULL,
                low_count INTEGER NOT NULL,
                site_map_json TEXT NOT NULL,
                findings_json TEXT NOT NULL,
                skipped_actions_json TEXT NOT NULL,
                pdf_path TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS test_cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                analysis_id INTEGER NOT NULL,
                test_case_id TEXT NOT NULL,
                key TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                expected_result TEXT NOT NULL,
                priority TEXT NOT NULL,
                category TEXT NOT NULL,
                steps_json TEXT NOT NULL,
                status TEXT,
                details TEXT,
                error_message TEXT,
                screenshot_path TEXT,
                executed_url TEXT,
                FOREIGN KEY (analysis_id) REFERENCES analyses (id)
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS bug_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                analysis_id INTEGER NOT NULL,
                test_case_id TEXT NOT NULL,
                title TEXT NOT NULL,
                severity TEXT NOT NULL,
                steps_to_reproduce_json TEXT NOT NULL,
                expected_result TEXT NOT NULL,
                actual_result TEXT NOT NULL,
                suggested_fix TEXT NOT NULL,
                screenshot_path TEXT,
                FOREIGN KEY (analysis_id) REFERENCES analyses (id)
            )
            """
        )
        self.connection.commit()

    def save_analysis(self, analysis: AnalysisRun) -> AnalysisRun:
        cursor = self.connection.cursor()
        summary = analysis.summary_metrics
        cursor.execute(
            """
            INSERT INTO analyses (
                website_url, created_at, pages_scanned, tests_executed, passed, failed, skipped,
                critical_count, high_count, medium_count, low_count, site_map_json,
                findings_json, skipped_actions_json, pdf_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                analysis.website_url,
                analysis.created_at.isoformat(),
                summary.pages_scanned,
                summary.tests_executed,
                summary.passed,
                summary.failed,
                summary.skipped,
                summary.critical,
                summary.high,
                summary.medium,
                summary.low,
                analysis.site_map.model_dump_json(),
                json.dumps([item.model_dump() for item in analysis.findings]),
                json.dumps(analysis.skipped_actions),
                analysis.pdf_path,
            ),
        )
        analysis_id = cursor.lastrowid

        result_lookup = {result.test_case_id: result for result in analysis.execution_results}
        for case in analysis.test_cases:
            result = result_lookup.get(case.test_case_id)
            cursor.execute(
                """
                INSERT INTO test_cases (
                    analysis_id, test_case_id, key, title, description, expected_result, priority, category,
                    steps_json, status, details, error_message, screenshot_path, executed_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id,
                    case.test_case_id,
                    case.key,
                    case.title,
                    case.description,
                    case.expected_result,
                    case.priority,
                    case.category,
                    json.dumps(case.steps),
                    result.status if result else None,
                    result.details if result else None,
                    result.error_message if result else None,
                    result.screenshot_path if result else None,
                    result.executed_url if result else None,
                ),
            )

        for report in analysis.bug_reports:
            cursor.execute(
                """
                INSERT INTO bug_reports (
                    analysis_id, test_case_id, title, severity, steps_to_reproduce_json,
                    expected_result, actual_result, suggested_fix, screenshot_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id,
                    report.test_case_id,
                    report.title,
                    report.severity,
                    json.dumps(report.steps_to_reproduce),
                    report.expected_result,
                    report.actual_result,
                    report.suggested_fix,
                    report.screenshot_path,
                ),
            )

        self.connection.commit()
        return analysis.model_copy(update={"analysis_id": analysis_id})

    def list_history(self) -> list[HistoryItem]:
        cursor = self.connection.cursor()
        rows = cursor.execute(
            """
            SELECT * FROM analyses
            ORDER BY datetime(created_at) DESC
            """
        ).fetchall()
        items = []
        for row in rows:
            items.append(
                HistoryItem(
                    analysis_id=row["id"],
                    website_url=row["website_url"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                    summary_metrics=SummaryMetrics(
                        pages_scanned=row["pages_scanned"],
                        tests_executed=row["tests_executed"],
                        passed=row["passed"],
                        failed=row["failed"],
                        skipped=row["skipped"],
                        critical=row["critical_count"],
                        high=row["high_count"],
                        medium=row["medium_count"],
                        low=row["low_count"],
                    ),
                    pdf_path=row["pdf_path"],
                )
            )
        return items

    def get_analysis(self, analysis_id: int) -> AnalysisRun | None:
        cursor = self.connection.cursor()
        analysis_row = cursor.execute("SELECT * FROM analyses WHERE id = ?", (analysis_id,)).fetchone()
        if analysis_row is None:
            return None

        case_rows = cursor.execute("SELECT * FROM test_cases WHERE analysis_id = ? ORDER BY id", (analysis_id,)).fetchall()
        bug_rows = cursor.execute("SELECT * FROM bug_reports WHERE analysis_id = ? ORDER BY id", (analysis_id,)).fetchall()

        test_cases = []
        execution_results = []
        for row in case_rows:
            test_cases.append(
                TestCase(
                    test_case_id=row["test_case_id"],
                    key=row["key"],
                    title=row["title"],
                    description=row["description"],
                    expected_result=row["expected_result"],
                    priority=row["priority"],
                    category=row["category"],
                    steps=json.loads(row["steps_json"]),
                )
            )
            execution_results.append(
                TestResult(
                    test_case_id=row["test_case_id"],
                    status=row["status"],
                    executed_url=row["executed_url"],
                    details=row["details"] or "",
                    error_message=row["error_message"],
                    screenshot_path=row["screenshot_path"],
                )
            )

        bug_reports = [
            BugReport(
                test_case_id=row["test_case_id"],
                title=row["title"],
                severity=row["severity"],
                steps_to_reproduce=json.loads(row["steps_to_reproduce_json"]),
                expected_result=row["expected_result"],
                actual_result=row["actual_result"],
                suggested_fix=row["suggested_fix"],
                screenshot_path=row["screenshot_path"],
            )
            for row in bug_rows
        ]

        from app.models.schemas import Finding, SiteMap

        return AnalysisRun(
            analysis_id=analysis_row["id"],
            website_url=analysis_row["website_url"],
            created_at=datetime.fromisoformat(analysis_row["created_at"]),
            site_map=SiteMap.model_validate_json(analysis_row["site_map_json"]),
            test_cases=test_cases,
            execution_results=execution_results,
            findings=[Finding(**item) for item in json.loads(analysis_row["findings_json"])],
            bug_reports=bug_reports,
            summary_metrics=SummaryMetrics(
                pages_scanned=analysis_row["pages_scanned"],
                tests_executed=analysis_row["tests_executed"],
                passed=analysis_row["passed"],
                failed=analysis_row["failed"],
                skipped=analysis_row["skipped"],
                critical=analysis_row["critical_count"],
                high=analysis_row["high_count"],
                medium=analysis_row["medium_count"],
                low=analysis_row["low_count"],
            ),
            skipped_actions=json.loads(analysis_row["skipped_actions_json"]),
            pdf_path=analysis_row["pdf_path"],
        )

    def update_pdf_path(self, analysis_id: int, pdf_path: str) -> None:
        self.connection.execute("UPDATE analyses SET pdf_path = ? WHERE id = ?", (pdf_path, analysis_id))
        self.connection.commit()
