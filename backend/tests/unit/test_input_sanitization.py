"""Unit tests for input sanitization across domain, DTOs, presentation, jobs, and mail."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import Decimal
from email.message import EmailMessage as MimeEmailMessage
from uuid import uuid4

import pytest
from app.application.dto.organization import (
    CreateDepartmentCommand,
    CreateUserCommand,
    UpdateUserCommand,
)
from app.application.dto.workforce import (
    CreateHolidayCommand,
    CreateLeaveRequestCommand,
    CreateShiftPatternCommand,
)
from app.application.jobs.report_jobs import (
    ReportJobHandlers,
    render_attendance_csv,
    render_attendance_pdf,
)
from app.application.services.audit_service import sanitize_audit_payload
from app.domain.entities import (
    AttendanceSummary,
    Department,
    LeaveRequest,
    SystemLog,
    Tenant,
    User,
)
from app.domain.enums import (
    AttendanceStatus,
    LeaveType,
    ShiftType,
    SystemAction,
)
from app.domain.exceptions import ValidationError
from app.domain.ports.mailer import EmailMessage
from app.domain.sanitization import (
    neutralize_csv_formula,
    sanitize_email_address,
    sanitize_http_url,
    sanitize_optional_http_url,
    sanitize_optional_text,
    sanitize_required_text,
    sanitize_tenant_slug,
    sanitize_timezone,
    scrub_header_text,
    scrub_log_text,
)
from app.domain.value_objects import AuditContext, Email
from app.infrastructure.mail.mailer import SmtpMailer
from app.infrastructure.reporting.pdf_renderer import ReportLabPdfRenderer
from app.presentation.api.v1.departments import CreateDepartmentRequest
from app.presentation.api.v1.leave import CreateLeaveRequestBody
from app.presentation.api.v1.onboarding import RegisterTenantRequest
from app.presentation.api.v1.users import UpdateUserRequest
from pydantic import ValidationError as PydanticValidationError
from tests.unit.identity.fakes import FakeMailer
from tests.unit.workforce.fakes import InMemoryWorkforceStore, InMemoryWorkforceUnitOfWork


def test_plain_text_normalization_and_control_character_rejection() -> None:
    assert sanitize_required_text("  Cafe\u0301  ", field="name") == "Café"
    assert sanitize_optional_text("   ", field="name") is None
    assert sanitize_optional_text(None, field="name") is None
    assert sanitize_required_text(" line1\r\nline2\r\n ", field="notes", multiline=True) == (
        "line1\nline2"
    )
    assert sanitize_optional_text("a\tb", field="notes", multiline=True) == "a\tb"

    for unsafe in ("bad\x00text", "bad\x7ftext", "bad\u202etext", "bad\nline"):
        with pytest.raises(ValidationError):
            sanitize_required_text(unsafe, field="name")
        with pytest.raises(ValidationError):
            sanitize_optional_text(unsafe, field="name")

    with pytest.raises(ValidationError):
        sanitize_required_text("   ", field="name")
    with pytest.raises(ValidationError):
        sanitize_required_text("x" * 11, field="name", max_length=10)
    with pytest.raises(ValidationError):
        sanitize_required_text(123, field="name")  # type: ignore[arg-type]


def test_slug_timezone_and_email_validation() -> None:
    assert sanitize_tenant_slug("  Acme-Corp  ") == "acme-corp"
    for bad_slug in ("-bad", "bad_slug", "bad slug", "a" * 64, "café"):
        with pytest.raises(ValidationError):
            sanitize_tenant_slug(bad_slug)

    assert sanitize_timezone(" America/New_York ") == "America/New_York"
    for bad_tz in ("Mars/Olympus", "America/New_York\r\nX: y", ""):
        with pytest.raises(ValidationError):
            sanitize_timezone(bad_tz)

    assert sanitize_email_address("  Alice@Example.COM ") == "alice@example.com"
    assert Email(" Alice@Example.COM ").value == "alice@example.com"
    for bad_email in (
        "victim@example.com\r\nBcc: attacker@example.com",
        "victim@example.com\nBcc: attacker@example.com",
        "a b@example.com",
        "",
        "missing-at.example.com",
    ):
        with pytest.raises(ValidationError):
            Email(bad_email)


def test_http_url_validation_and_header_log_scrubbing() -> None:
    assert sanitize_http_url(" https://example.com/docs?q=1 ", field="url") == (
        "https://example.com/docs?q=1"
    )
    assert sanitize_optional_http_url("   ", field="url") is None
    assert sanitize_optional_http_url(None, field="url") is None

    for bad_url in (
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "ftp://example.com/file",
        "https://user:pass@example.com/file",
        "https://example.com/\nInjected",
        "https://example.com\\evil",
        "/relative/path",
        "https://" + "a" * 501 + ".com",
    ):
        with pytest.raises(ValidationError):
            sanitize_http_url(bad_url, field="url")

    assert scrub_header_text("Mozilla/5.0\r\nX-Injected: 1") == "Mozilla/5.0 X-Injected: 1"
    assert scrub_header_text("Agent\x00Name\t v1 ") == "Agent Name v1"
    assert scrub_header_text("x" * 20, max_length=5) == "xxxxx"
    assert scrub_header_text("   ") is None
    assert scrub_header_text(None) is None  # type: ignore[arg-type]

    assert scrub_log_text("ok\x00\nnext\r\nline\tend") == "ok\nnext\nline\tend"
    assert scrub_log_text("abcdef", max_length=3) == "abc"


def test_csv_formula_neutralization_edge_cases() -> None:
    assert neutralize_csv_formula("=SUM(A1)") == "'=SUM(A1)"
    assert neutralize_csv_formula("+1+1") == "'+1+1"
    assert neutralize_csv_formula("-2+3") == "'-2+3"
    assert neutralize_csv_formula("@cmd") == "'@cmd"
    assert neutralize_csv_formula("  =cmd") == "'  =cmd"
    assert neutralize_csv_formula("\t=cmd") == "'\t=cmd"
    assert neutralize_csv_formula("\x00") == ""
    assert neutralize_csv_formula("Alice") == "Alice"
    assert neutralize_csv_formula("") == ""


def test_entities_and_commands_sanitize_untrusted_text() -> None:
    tid = uuid4()
    dept = Department(
        tenant_id=tid,
        department_name="  Engineering  ",
        description=" line1\r\nline2 ",
        location="  Floor 2  ",
    )
    assert dept.department_name == "Engineering"
    assert dept.description == "line1\nline2"
    assert dept.location == "Floor 2"

    with pytest.raises(ValidationError):
        Tenant(tenant_id=tid, slug="acme", name="Acme", timezone="Not/AZone")
    with pytest.raises(ValidationError):
        User(
            tenant_id=tid,
            email="alice@acme.com",
            password_hash="hash",
            first_name="Ali\x00ce",
            last_name="Anderson",
            hire_date=date(2025, 1, 10),
        )
    with pytest.raises(ValidationError):
        LeaveRequest(
            tenant_id=tid,
            user_id=10,
            leave_type=LeaveType.ANNUAL,
            start_date=date(2026, 7, 1),
            end_date=date(2026, 7, 2),
            days_requested=2,
            attachment_url="javascript:alert(1)",
        )

    user_cmd = CreateUserCommand(
        email="  ALICE@Acme.com ",
        password="Password123!",
        first_name="  Alice  ",
        last_name="  Anderson  ",
        job_title="   ",
    )
    assert user_cmd.email == "alice@acme.com"
    assert user_cmd.first_name == "Alice"
    assert user_cmd.job_title is None
    with pytest.raises(ValidationError):
        CreateUserCommand(
            email="alice@acme.com",
            password="Password123!",
            first_name="Ali\x00ce",
            last_name="Anderson",
        )
    with pytest.raises(ValidationError):
        UpdateUserCommand(first_name="   ")

    dept_cmd = CreateDepartmentCommand(
        department_name="  Ops  ",
        description=" line1\r\nline2 ",
        location="   ",
    )
    assert dept_cmd.department_name == "Ops"
    assert dept_cmd.description == "line1\nline2"
    assert dept_cmd.location is None

    with pytest.raises(ValidationError):
        CreateShiftPatternCommand(
            pattern_name="Night\x00Watch",
            shift_type=ShiftType.NIGHT,
            start_time=time(22, 0),
            end_time=time(6, 0),
            is_overnight=True,
        )
    holiday_cmd = CreateHolidayCommand(
        holiday_name="  New Year  ",
        holiday_date=date(2026, 1, 1),
        description="  closed  ",
    )
    assert holiday_cmd.holiday_name == "New Year"
    assert holiday_cmd.description == "closed"

    with pytest.raises(ValidationError):
        CreateLeaveRequestCommand(
            leave_type=LeaveType.ANNUAL,
            start_date=date(2026, 7, 1),
            end_date=date(2026, 7, 2),
            attachment_url="data:text/html,evil",
        )
    leave_cmd = CreateLeaveRequestCommand(
        leave_type=LeaveType.ANNUAL,
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 2),
        reason="  Family\r\ntrip  ",
        attachment_url="https://files.example.com/doc.pdf",
    )
    assert leave_cmd.reason == "Family\ntrip"
    assert leave_cmd.attachment_url == "https://files.example.com/doc.pdf"


def test_system_log_and_email_message_hardening() -> None:
    tid = uuid4()
    log = SystemLog(
        tenant_id=tid,
        action=SystemAction.LOGIN,
        table_affected="  users  ",
        record_id="  42  ",
        user_agent="Agent\r\nX-Injected: 1",
        request_id="  req-1  ",
    )
    assert log.table_affected == "users"
    assert log.record_id == "42"
    assert log.user_agent == "Agent X-Injected: 1"
    assert log.request_id == "req-1"

    with pytest.raises(ValidationError):
        SystemLog(tenant_id=tid, action=SystemAction.LOGIN, request_id="bad\x00id")

    ctx = AuditContext.from_request(
        request_id=" req-2 ",
        ip_address=" 203.0.113.5 ",
        user_agent="Browser\r\nInjected",
    )
    assert ctx.request_id == "req-2"
    assert ctx.ip_address == "203.0.113.5"
    assert ctx.user_agent == "Browser Injected"

    message = EmailMessage(
        to=(" Alice@Example.com ",),
        subject="  Report Ready  ",
        text_body="Hello\x00\nWorld",
        html_body="<p>Hi\x00</p>",
        reply_to="   ",
    )
    assert message.to == ("alice@example.com",)
    assert message.subject == "Report Ready"
    assert message.text_body == "Hello\nWorld"
    assert message.html_body == "<p>Hi</p>"
    assert message.reply_to is None

    for bad_kwargs in (
        {"to": (), "subject": "Hi", "text_body": "Body"},
        {
            "to": ("victim@example.com\r\nBcc: x@example.com",),
            "subject": "Hi",
            "text_body": "B",
        },
        {
            "to": ("alice@example.com",),
            "subject": "Hi\r\nBcc: x@example.com",
            "text_body": "B",
        },
        {
            "to": ("alice@example.com",),
            "subject": "Hi",
            "text_body": "Body",
            "reply_to": "victim@example.com\nBcc: x@example.com",
        },
    ):
        with pytest.raises(ValidationError):
            EmailMessage(**bad_kwargs)  # type: ignore[arg-type]


def test_presentation_request_schemas_reject_and_sanitize() -> None:
    req = CreateDepartmentRequest(
        department_name="  Engineering  ",
        description=" line1\r\nline2 ",
        location="  HQ  ",
    )
    assert req.department_name == "Engineering"
    assert req.description == "line1\nline2"
    assert req.location == "HQ"

    with pytest.raises(PydanticValidationError):
        CreateDepartmentRequest(department_name="Engineering\x00")
    with pytest.raises(PydanticValidationError):
        CreateDepartmentRequest(department_name="Engineering", unexpected="mass-assignment")
    with pytest.raises(PydanticValidationError):
        UpdateUserRequest(first_name="   ")

    with pytest.raises(PydanticValidationError):
        CreateLeaveRequestBody(
            leave_type=LeaveType.ANNUAL,
            start_date=date(2026, 7, 1),
            end_date=date(2026, 7, 2),
            attachment_url="javascript:alert(1)",
        )

    register = RegisterTenantRequest(
        tenant_slug="Acme",
        tenant_name="  Acme Corp  ",
        admin_email="admin@acme.com",
        admin_password="Password123!",
        admin_first_name="  Admin  ",
        admin_last_name="  User  ",
        timezone=" America/New_York ",
    )
    assert register.tenant_slug == "acme"
    assert register.tenant_name == "Acme Corp"
    assert register.admin_first_name == "Admin"
    assert register.timezone == "America/New_York"

    with pytest.raises(PydanticValidationError):
        RegisterTenantRequest(
            tenant_slug="acme",
            tenant_name="Acme Corp",
            admin_email="admin@acme.com",
            admin_password="Password123!",
            admin_first_name="Admin",
            admin_last_name="User",
            timezone="Mars/Olympus",
        )


def test_csv_export_neutralizes_formulas_and_pdf_escapes_title() -> None:
    tid = uuid4()
    summary = AttendanceSummary(
        tenant_id=tid,
        user_id=10,
        attendance_summary_date=date(2026, 7, 1),
        employee_id="EMP000010",
        full_name="=HYPERLINK(\"http://evil\",\"click\")",
        department_name="Engineering",
        status=AttendanceStatus.PRESENT,
        total_hours=Decimal("8.00"),
        overtime_hours=Decimal("0.00"),
        clock_in_time=datetime(2026, 7, 1, 9, 0, tzinfo=UTC),
        clock_out_time=datetime(2026, 7, 1, 17, 0, tzinfo=UTC),
        supervisor_name="@SUM(1,2)",
    )
    csv_text = render_attendance_csv([summary]).decode("utf-8")
    assert "'=HYPERLINK" in csv_text
    assert "'@SUM(1,2)" in csv_text

    class _CapturingRenderer:
        def __init__(self) -> None:
            self.title = ""

        def render_table_pdf(
            self,
            *,
            title: str,
            headers: list[str],
            rows: list[list[str]],
        ) -> bytes:
            _ = (headers, rows)
            self.title = title
            return b"%PDF-fake"

    renderer = _CapturingRenderer()
    assert (
        render_attendance_pdf(
            [summary],
            title="July\r\nInjected",
            pdf_renderer=renderer,
        )
        == b"%PDF-fake"
    )
    assert renderer.title == "July Injected"

    pdf_bytes = ReportLabPdfRenderer().render_table_pdf(
        title="<img src=x onerror=alert(1)> July",
        headers=("Employee",),
        rows=(("Alice",),),
    )
    assert pdf_bytes.startswith(b"%PDF")
    assert b"July" in pdf_bytes

    fallback_pdf = render_attendance_pdf([summary], title="July (Evil) \\ Report")
    assert fallback_pdf.startswith(b"%PDF-1.4\n")
    assert b"July \\(Evil\\) \\\\ Report" in fallback_pdf


async def test_email_job_and_smtp_mime_sanitize_headers() -> None:
    mailer = FakeMailer()
    handlers = ReportJobHandlers(
        uow_factory=lambda: InMemoryWorkforceUnitOfWork(InMemoryWorkforceStore()),
        mailer=mailer,
    )
    result = await handlers.send_email(
        {
            "to": " Alice@Example.com ",
            "subject": "  Report Ready  ",
            "text_body": "Attached.",
            "reply_to": "   ",
        }
    )
    assert result == {"sent": True, "recipients": 1}
    assert mailer.sent[0].to == ("alice@example.com",)
    assert mailer.sent[0].reply_to is None

    for bad_payload in (
        {"to": 123, "subject": "Hi", "text_body": "Body"},
        {
            "to": ["victim@example.com\r\nBcc: attacker@example.com"],
            "subject": "Hi",
            "text_body": "Body",
        },
        {"to": ["alice@example.com"], "subject": "Hi\nBcc: attacker@example.com", "text_body": "B"},
        {"to": ["alice@example.com"], "subject": 123, "text_body": "Body"},
    ):
        with pytest.raises(ValidationError):
            await handlers.send_email(bad_payload)

    captured: list[MimeEmailMessage] = []

    async def _capture(mime: MimeEmailMessage) -> None:
        captured.append(mime)

    smtp = SmtpMailer(
        host="smtp.example.com",
        sender=" sender@example.com ",
        transport_send=_capture,
    )
    await smtp.send(
        EmailMessage(
            to=(" ALICE@Example.com ",),
            subject="  Report Ready  ",
            text_body="Attached.",
            reply_to=" support@example.com ",
        )
    )
    assert len(captured) == 1
    mime = captured[0]
    assert mime["From"] == "sender@example.com"
    assert mime["To"] == "alice@example.com"
    assert mime["Subject"] == "Report Ready"
    assert mime["Reply-To"] == "support@example.com"

    with pytest.raises(ValidationError):
        SmtpMailer(host="smtp.example.com", sender="bad\r\nsender@example.com")._build_mime(
            EmailMessage(to=("alice@example.com",), subject="Hi", text_body="Body")
        )


def test_audit_payload_sanitization_redacts_and_scrubs() -> None:
    assert sanitize_audit_payload(None) is None
    payload = sanitize_audit_payload(
        {
            "api_key": "super-secret",
            "passphrase": "hidden",
            "note": "ok\x00\u202e",
            "nested": {
                "Authorization": "Bearer secret",
                "items": ["a\x00b", 3],
            },
            "bad\x00key": "value",
        }
    )
    assert payload is not None
    assert payload["api_key"] == "[REDACTED]"
    assert payload["passphrase"] == "[REDACTED]"
    assert payload["note"] == "ok"
    assert payload["nested"] == {"Authorization": "[REDACTED]", "items": ["ab", 3]}
    assert "badkey" in payload
