"""Async report export (CSV & PDF), summary refresh, and email dispatch job handlers.

Pure Python stdlib + domain ports only; delegates PDF generation to an optional
``PdfRendererPort`` (e.g., ReportLab adapter) or uses a built-in valid PDF 1.4 fallback.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any
from uuid import UUID

from app.application.jobs.job_runner import InProcessJobRunner
from app.domain.entities import AttendanceSummary
from app.domain.exceptions import ValidationError
from app.domain.ports import (
    EmailMessage,
    MailerPort,
    PdfRendererPort,
    WorkforceUnitOfWork,
)
from app.domain.sanitization import neutralize_csv_formula, scrub_header_text

JOB_EXPORT_ATTENDANCE_CSV = "reports.export_attendance_csv"
JOB_EXPORT_ATTENDANCE_PDF = "reports.export_attendance_pdf"
JOB_REFRESH_ATTENDANCE_SUMMARY = "attendance.refresh_summary"
JOB_SEND_EMAIL = "mail.send_email"

_CSV_HEADERS = (
    "Date",
    "Employee ID",
    "Full Name",
    "Department",
    "Status",
    "Clock In",
    "Clock Out",
    "Total Hours",
    "Overtime Hours",
    "Supervisor",
)


def _require_string_payload(payload: dict[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a string", field=field)
    return value


def _summary_to_row(item: AttendanceSummary) -> list[str]:
    return [
        item.attendance_summary_date.isoformat(),
        item.employee_id or "",
        item.full_name or "",
        item.department_name or "",
        item.status.value if item.status is not None else "",
        item.clock_in_time.isoformat() if item.clock_in_time is not None else "",
        item.clock_out_time.isoformat() if item.clock_out_time is not None else "",
        f"{item.total_hours:.2f}" if item.total_hours is not None else "",
        f"{item.overtime_hours:.2f}" if item.overtime_hours is not None else "",
        item.supervisor_name or "",
    ]


def render_attendance_csv(records: Sequence[AttendanceSummary]) -> bytes:
    """Serialize attendance summary rows into UTF-8 RFC-4180 CSV bytes.

    String cells are guarded against spreadsheet formula injection by prefixing
    cells that begin with formula-trigger characters (``=``, ``+``, ``-``, ``@``).
    """
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_CSV_HEADERS)
    for item in records:
        writer.writerow([neutralize_csv_formula(cell) for cell in _summary_to_row(item)])
    return buf.getvalue().encode("utf-8")


def _escape_pdf_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .encode("ascii", errors="replace")
        .decode("ascii")
    )


def _render_stdlib_pdf(
    *,
    title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> bytes:
    """Generate a valid minimal PDF 1.4 document using only the Python standard library."""
    lines: list[str] = [title, "-" * min(80, max(20, len(title))), " | ".join(headers)]
    for row in rows:
        lines.append(" | ".join(row))

    stream_cmds = ["BT", "/F1 9 Tf", "40 760 Td", "14 TL"]
    for idx, line in enumerate(lines[:48]):
        escaped = _escape_pdf_text(line[:110])
        if idx == 0:
            stream_cmds.append(f"({escaped}) Tj")
        else:
            stream_cmds.append(f"T* ({escaped}) Tj")
    stream_cmds.append("ET")
    stream_bytes = "\n".join(stream_cmds).encode("latin-1")

    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]

    output = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(output))
        output.extend(obj)

    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        output.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)


def render_attendance_pdf(
    records: Sequence[AttendanceSummary],
    *,
    title: str = "Attendance Summary Report",
    pdf_renderer: PdfRendererPort | None = None,
) -> bytes:
    """Render attendance summary rows into PDF bytes via ReportLab port or stdlib fallback."""
    safe_title = scrub_header_text(title, max_length=200) or "Attendance Summary Report"
    rows = [_summary_to_row(item) for item in records]
    if pdf_renderer is not None:
        return pdf_renderer.render_table_pdf(title=safe_title, headers=_CSV_HEADERS, rows=rows)
    return _render_stdlib_pdf(title=safe_title, headers=_CSV_HEADERS, rows=rows)


class ReportJobHandlers:
    """Async background job handlers for CSV/PDF exports, view refresh, and email dispatch."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], WorkforceUnitOfWork],
        pdf_renderer: PdfRendererPort | None = None,
        mailer: MailerPort | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._pdf_renderer = pdf_renderer
        self._mailer = mailer

    async def export_attendance_csv(self, payload: dict[str, Any]) -> bytes:
        records = await self._load_summaries(payload)
        return render_attendance_csv(records)

    async def export_attendance_pdf(self, payload: dict[str, Any]) -> bytes:
        records = await self._load_summaries(payload)
        title = str(payload.get("title") or "Attendance Summary Report")
        return render_attendance_pdf(records, title=title, pdf_renderer=self._pdf_renderer)

    async def refresh_attendance_summary(self, payload: dict[str, Any]) -> dict[str, Any]:
        concurrently = bool(payload.get("concurrently", True))
        async with self._uow_factory() as uow:
            await uow.attendance_summaries.refresh_materialized_view(concurrently=concurrently)
            await uow.commit()
        return {"refreshed": True, "concurrently": concurrently}

    async def send_email(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._mailer is None:
            return {"sent": False, "reason": "mailer_not_configured"}
        raw_to = payload.get("to")
        recipients: tuple[str, ...]
        if isinstance(raw_to, str):
            recipients = (raw_to,)
        elif isinstance(raw_to, (list, tuple, set, frozenset)):
            recipients = tuple(str(x) for x in raw_to)
        else:
            raise ValidationError("to must be a string or sequence of email addresses", field="to")
        subject = _require_string_payload(payload, "subject")
        text_body = _require_string_payload(payload, "text_body")
        html_value = payload.get("html_body")
        if html_value is not None and not isinstance(html_value, str):
            raise ValidationError("html_body must be a string", field="html_body")
        reply_value = payload.get("reply_to")
        if reply_value is not None and not isinstance(reply_value, str):
            raise ValidationError("reply_to must be a string", field="reply_to")
        await self._mailer.send(
            EmailMessage(
                to=recipients,
                subject=subject,
                text_body=text_body,
                html_body=html_value or None,
                reply_to=reply_value or None,
            )
        )
        return {"sent": True, "recipients": len(recipients)}

    def register_all(self, runner: InProcessJobRunner) -> None:
        """Register all standard background job handlers onto ``runner``."""
        runner.register(JOB_EXPORT_ATTENDANCE_CSV, self.export_attendance_csv)
        runner.register(JOB_EXPORT_ATTENDANCE_PDF, self.export_attendance_pdf)
        runner.register(JOB_REFRESH_ATTENDANCE_SUMMARY, self.refresh_attendance_summary)
        runner.register(JOB_SEND_EMAIL, self.send_email)

    async def _load_summaries(self, payload: dict[str, Any]) -> Sequence[AttendanceSummary]:
        raw_tid = payload["tenant_id"]
        tenant_id = raw_tid if isinstance(raw_tid, UUID) else UUID(str(raw_tid))
        raw_start = payload.get("start_date")
        raw_end = payload.get("end_date")
        start_date = (
            raw_start
            if isinstance(raw_start, date)
            else (date.fromisoformat(str(raw_start)) if raw_start else None)
        )
        end_date = (
            raw_end
            if isinstance(raw_end, date)
            else (date.fromisoformat(str(raw_end)) if raw_end else None)
        )
        raw_user_ids = payload.get("user_ids")
        user_ids = [int(u) for u in raw_user_ids] if raw_user_ids is not None else None
        limit = int(payload.get("limit", 1000))

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(tenant_id)
            return await uow.attendance_summaries.list_summaries(
                tenant_id,
                user_ids=user_ids,
                start_date=start_date,
                end_date=end_date,
                limit=limit,
                offset=0,
            )
