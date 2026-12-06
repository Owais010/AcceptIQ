import io
import json
import uuid
import hashlib
from html import escape as _html_escape


def escape(value: Any) -> str:
    return _html_escape(str(value), quote=True)
from datetime import datetime, timezone
from typing import Dict, Any, Tuple
from sqlmodel import Session, select

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable

from app.models import User
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact
from app.modules.issues.models import IssueRecord
from app.modules.signoff.models import ApprovalRecord

def report_assignments(db, release_id, items):
    grouped = {item.id: [] for item in items}
    for assignment in db.exec(select(Assignment).where(
            Assignment.release_id == release_id, Assignment.item_id.in_(list(grouped)),
            Assignment.status != "removed").order_by(Assignment.id)).all():
        grouped[assignment.item_id].append(assignment)
    return grouped

def assignment_summary(assignments):
    statuses = {assignment.status for assignment in assignments}
    return "mixed" if len(statuses) > 1 else next(iter(statuses), "unassigned")

def generate_canonical_json_audit(
    db: Session,
    release_id: uuid.UUID,
    approval: ApprovalRecord
) -> Tuple[Dict[str, Any], str, bytes]:
    cycle = db.get(ReleaseCycle, release_id)
    approver = db.get(User, approval.approver_id)

    # Fetch checklist and items
    checklist_ver = db.exec(
        select(ChecklistVersion)
        .where(ChecklistVersion.release_id == cycle.id)
        .where(ChecklistVersion.is_published == True)
        .order_by(ChecklistVersion.version_number.desc())
    ).first()

    items = db.exec(
        select(ChecklistItem)
        .where(ChecklistItem.checklist_version_id == checklist_ver.id)
    ).all() if checklist_ver else []

    assign_map = report_assignments(db, cycle.id, items)

    project_issues = db.exec(select(IssueRecord).join(ReleaseCycle, ReleaseCycle.id == IssueRecord.release_id)
                             .where(ReleaseCycle.project_id == cycle.project_id)).all()
    issues = [issue for issue in project_issues if issue.release_id == cycle.id or
              (issue.sync_metadata or {}).get("retest", {}).get("retest_release_id") == str(cycle.id)]

    sessions = db.exec(
        select(ExecutionSession)
        .where(ExecutionSession.release_id == cycle.id)
    ).all()

    is_demo = bool(getattr(approval, "is_demo_fixture", False) or getattr(cycle, "is_demo_fixture", False))
    canonical_data = {
        "acceptiq_audit_standard": "PS-07-ENTERPRISE-UAT",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "is_demo_fixture": is_demo,
        "provenance": "DEMONSTRATION FIXTURE - ILLUSTRATIVE DATA ONLY" if is_demo else "Persisted AcceptIQ release and approval records",
        "release": {
            "id": str(cycle.id),
            "build_id": cycle.build_id,
            "commit_sha": cycle.commit_sha,
            "environment": cycle.environment,
            "status": approval.action,
            "baseline_id": str(cycle.document_version_id) if cycle.document_version_id else None,
            "checklist_id": str(checklist_ver.id) if checklist_ver else None,
            "checklist_digest": checklist_ver.content_digest if checklist_ver else None,
            "is_demo_fixture": getattr(cycle, "is_demo_fixture", False)
        },
        "sign_off": {
            "id": str(approval.id),
            "action": approval.action,
            "statement": approval.statement,
            "approver_id": str(approver.id) if approver else "",
            "approver_email": approver.email if approver else "",
            "approver_name": approver.full_name if approver else "",
            "signed_at": approval.created_at.isoformat(),
            "is_demo_fixture": getattr(approval, "is_demo_fixture", False)
        },
        "checklist_summary": [
            {
                "criterion_key": item.criterion_key,
                "title": item.title,
                "is_mandatory": item.is_mandatory,
                "min_assurance_level": item.min_assurance_level,
                "assignment_status": assignment_summary(assign_map[item.id]),
                "assignments": [{"id": str(a.id), "tester_id": str(a.tester_id), "status": a.status,
                                 "is_required": a.is_required} for a in assign_map[item.id]],
                "verification_rule": item.verification_rule
            }
            for item in sorted(items, key=lambda x: x.criterion_key)
        ],
        "issues_summary": [
            {
                "id": str(iss.id),
                "title": iss.title,
                "severity": iss.severity,
                "status": iss.status,
                "external_key": iss.external_key,
                "original_release_id": str(iss.release_id),
                "original_session_id": str(iss.session_id) if iss.session_id else None,
                "retest": (iss.sync_metadata or {}).get("retest")
            }
            for iss in sorted(issues, key=lambda x: x.title)
        ],
        "execution_sessions_count": len(sessions),
        "execution_sessions": [{"id": str(s.id), "assignment_id": str(s.assignment_id),
            "build_id": s.build_id, "status": s.status, "verification_status": s.verification_status,
            "achieved_assurance_level": s.achieved_assurance_level} for s in sorted(sessions, key=lambda row: str(row.id))],
    }

    # Canonical sorted JSON string
    canonical_json_bytes = json.dumps(canonical_data, sort_keys=True, indent=2).encode("utf-8")
    digest = hashlib.sha256(canonical_json_bytes).hexdigest()

    return canonical_data, digest, canonical_json_bytes

def generate_audit_pdf(
    db: Session,
    release_id: uuid.UUID,
    approval: ApprovalRecord,
    digest: str
) -> bytes:
    cycle = db.get(ReleaseCycle, release_id)
    approver = db.get(User, approval.approver_id)

    checklist_ver = db.exec(
        select(ChecklistVersion)
        .where(ChecklistVersion.release_id == cycle.id)
        .where(ChecklistVersion.is_published == True)
        .order_by(ChecklistVersion.version_number.desc())
    ).first()

    items = db.exec(
        select(ChecklistItem)
        .where(ChecklistItem.checklist_version_id == checklist_ver.id)
    ).all() if checklist_ver else []

    assign_map = report_assignments(db, cycle.id, items)

    issues = db.exec(
        select(IssueRecord)
        .where(IssueRecord.release_id == cycle.id)
    ).all()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CertTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#1e1b4b"),
        spaceAfter=4
    )
    subtitle_style = ParagraphStyle(
        "CertSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#64748b"),
        spaceAfter=15
    )
    h2_style = ParagraphStyle(
        "CertH2",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=12,
        spaceAfter=6
    )
    body_style = ParagraphStyle(
        "CertBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#334155")
    )
    mono_style = ParagraphStyle(
        "CertMono",
        parent=styles["Normal"],
        fontName="Courier",
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#0f172a")
    )

    story = []

    # Title & Subtitle
    story.append(Paragraph("AcceptIQ Enterprise Release Certificate", title_style))
    story.append(Paragraph(f"Official Business Owner Sign-Off Audit & Verification Record", subtitle_style))

    is_demo = bool(getattr(approval, "is_demo_fixture", False) or getattr(cycle, "is_demo_fixture", False))
    if is_demo:
        demo_style = ParagraphStyle(
            "DemoBanner",
            parent=styles["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=14,
            textColor=colors.HexColor("#92400e"),
            alignment=1
        )
        t_demo = Table([[Paragraph("DEMONSTRATION FIXTURE — ILLUSTRATIVE DATA ONLY (NOT PRODUCTION PROOF)", demo_style)]], colWidths=[530])
        t_demo.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef3c7")),
            ("BOX", (0, 0), (-1, -1), 1.5, colors.HexColor("#f59e0b")),
            ("PADDING", (0, 0), (-1, -1), 8),
        ]))
        story.append(t_demo)
        story.append(Spacer(1, 8))

    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#e2e8f0"), spaceAfter=12))

    # Certificate Summary Table
    meta_data = [
        [
            Paragraph("<b>Release Build:</b>", body_style),
            Paragraph(f"{cycle.build_id}", body_style),
            Paragraph("<b>Environment:</b>", body_style),
            Paragraph(f"{cycle.environment}", body_style)
        ],
        [
            Paragraph("<b>Commit SHA:</b>", body_style),
            Paragraph(f"{cycle.commit_sha or 'N/A'}", mono_style),
            Paragraph("<b>Sign-Off Status:</b>", body_style),
            Paragraph(f"<font color='#059669'><b>{approval.action.upper()}</b></font>", body_style)
        ],
        [
            Paragraph("<b>Authorized Approver:</b>", body_style),
            Paragraph(f"{approver.full_name or approver.email if approver else 'Authorized Owner'}", body_style),
            Paragraph("<b>Date of Signature:</b>", body_style),
            Paragraph(f"{approval.created_at.strftime('%Y-%m-%d %H:%M:%S UTC')}", body_style)
        ]
    ]
    t_meta = Table(meta_data, colWidths=[110, 160, 110, 150])
    t_meta.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#cbd5e1")),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t_meta)
    story.append(Spacer(1, 10))

    # Formal Approval Statement
    story.append(Paragraph("Human Approval Statement", h2_style))
    quote_data = [[Paragraph(f"<i>\"{escape(approval.statement)}\"</i>", body_style)]]
    t_quote = Table(quote_data, colWidths=[530])
    t_quote.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#eff6ff")),
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#bfdbfe")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(t_quote)
    story.append(Spacer(1, 12))

    # Checklist Breakdown Table
    story.append(Paragraph(f"Acceptance Checklist Verification ({len(items)} Items)", h2_style))
    items_table_data = [
        [
            Paragraph("<b>Key</b>", body_style),
            Paragraph("<b>Title</b>", body_style),
            Paragraph("<b>Tier</b>", body_style),
            Paragraph("<b>Mandatory</b>", body_style),
            Paragraph("<b>Outcome</b>", body_style)
        ]
    ]
    for item in sorted(items, key=lambda x: x.criterion_key):
        status_text = assignment_summary(assign_map[item.id]).upper()
        outcome_color = "#059669" if status_text == "PASSED" else "#dc2626"
        items_table_data.append([
            Paragraph(escape(item.criterion_key), mono_style),
            Paragraph(escape(item.title), body_style),
            Paragraph(f"{item.min_assurance_level}", mono_style),
            Paragraph("Yes" if item.is_mandatory else "No", body_style),
            Paragraph(f"<font color='{outcome_color}'><b>{status_text}</b></font>", body_style)
        ])
    t_items = Table(items_table_data, colWidths=[55, 265, 45, 65, 100])
    t_items.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#cbd5e1")),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
        ("PADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t_items)
    story.append(Spacer(1, 14))

    # Cryptographic Digest Box
    story.append(Paragraph("Cryptographic Proof & Canonical Digest", h2_style))
    digest_box_data = [
        [Paragraph(f"<b>SHA-256 Digest:</b> <font face='Courier' size='7'>{digest}</font>", body_style)],
        [Paragraph("This certificate is cryptographically anchored in AcceptIQ immutable audit logs.", subtitle_style)]
    ]
    t_digest = Table(digest_box_data, colWidths=[530])
    t_digest.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fdf4ff")),
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#f0abfc")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(t_digest)

    doc.build(story)
    return buffer.getvalue()
