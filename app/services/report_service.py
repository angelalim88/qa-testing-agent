from __future__ import annotations

from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.config import settings
from app.models.schemas import AnalysisRun


class ReportService:
    def generate_pdf(self, analysis: AnalysisRun) -> str:
        parsed = urlparse(analysis.website_url)
        host = parsed.netloc.replace(".", "_") or "website"
        stamp = analysis.created_at.strftime("%Y_%m_%d")
        pdf_path = settings.reports_dir / f"qa_report_{host}_{stamp}.pdf"

        doc = SimpleDocTemplate(str(pdf_path), pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm, topMargin=1.5 * cm)
        styles = getSampleStyleSheet()
        title_style = styles["Heading1"]
        section_style = styles["Heading2"]
        body_style = styles["BodyText"]
        body_style.spaceAfter = 8
        small_style = ParagraphStyle("Small", parent=styles["BodyText"], fontSize=9, leading=12)

        elements = [
            Paragraph("QA Testing Agent Report", title_style),
            Paragraph(f"Website: {analysis.website_url}", body_style),
            Paragraph(f"Generated at: {analysis.created_at.isoformat()}", body_style),
            Spacer(1, 0.3 * cm),
            Paragraph("QA Summary", section_style),
        ]

        summary = analysis.summary_metrics
        summary_table = Table(
            [
                ["Pages Scanned", summary.pages_scanned, "Tests Executed", summary.tests_executed],
                ["Passed", summary.passed, "Failed", summary.failed],
                ["Skipped", summary.skipped, "Critical", summary.critical],
                ["High", summary.high, "Medium", summary.medium],
                ["Low", summary.low, "PDF Path", analysis.pdf_path or "Pending"],
            ],
            colWidths=[4 * cm, 3 * cm, 4 * cm, 6 * cm],
        )
        summary_table.setStyle(self._table_style())
        elements.extend([summary_table, Spacer(1, 0.4 * cm)])

        elements.append(Paragraph("Site Overview", section_style))
        for page in analysis.site_map.pages:
            elements.append(Paragraph(f"{page.title} ({page.page_type})<br/>{page.url}", small_style))

        elements.extend([Spacer(1, 0.4 * cm), Paragraph("Generated Test Cases", section_style)])
        case_rows = [["ID", "Title", "Priority", "Expected Result"]]
        case_rows.extend([[case.test_case_id, case.title, case.priority, case.expected_result] for case in analysis.test_cases])
        case_table = Table(case_rows, colWidths=[2 * cm, 6 * cm, 2.5 * cm, 7 * cm])
        case_table.setStyle(self._table_style())
        elements.extend([case_table, PageBreak()])

        elements.append(Paragraph("Execution Results", section_style))
        result_rows = [["ID", "Status", "URL", "Details"]]
        for result in analysis.execution_results:
            result_rows.append([result.test_case_id, result.status, result.executed_url or "-", result.details])
        result_table = Table(result_rows, colWidths=[2 * cm, 2.2 * cm, 5 * cm, 8.3 * cm])
        result_table.setStyle(self._table_style())
        elements.extend([result_table, Spacer(1, 0.4 * cm)])

        elements.append(Paragraph("Findings", section_style))
        if analysis.findings:
            for finding in analysis.findings:
                elements.append(Paragraph(f"[{finding.severity}] {finding.summary}", body_style))
                elements.append(Paragraph(f"Evidence: {finding.evidence}", small_style))
        else:
            elements.append(Paragraph("No failed tests were found in this run.", body_style))

        elements.extend([Spacer(1, 0.4 * cm), Paragraph("Bug Reports", section_style)])
        if analysis.bug_reports:
            for bug in analysis.bug_reports:
                elements.append(Paragraph(f"{bug.title} ({bug.severity})", body_style))
                elements.append(Paragraph(f"Expected: {bug.expected_result}", small_style))
                elements.append(Paragraph(f"Actual: {bug.actual_result}", small_style))
                elements.append(Paragraph(f"Suggested Fix: {bug.suggested_fix}", small_style))
        else:
            elements.append(Paragraph("No bug reports generated.", body_style))

        elements.extend([Spacer(1, 0.4 * cm), Paragraph("Skipped Actions", section_style)])
        if analysis.skipped_actions:
            for item in analysis.skipped_actions:
                elements.append(Paragraph(item, body_style))
        else:
            elements.append(Paragraph("No actions were skipped by the safety policy.", body_style))

        screenshot_paths = [result.screenshot_path for result in analysis.execution_results if result.screenshot_path]
        if screenshot_paths:
            elements.extend([PageBreak(), Paragraph("Failure Screenshots", section_style)])
            for screenshot in screenshot_paths[:4]:
                image_path = Path(screenshot)
                if image_path.exists():
                    elements.append(Paragraph(image_path.name, small_style))
                    elements.append(Image(str(image_path), width=16 * cm, height=9 * cm, kind="proportional"))
                    elements.append(Spacer(1, 0.25 * cm))

        doc.build(elements)
        return str(pdf_path)

    def _table_style(self) -> TableStyle:
        return TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d1d5db")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("LEADING", (0, 0), (-1, -1), 11),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
