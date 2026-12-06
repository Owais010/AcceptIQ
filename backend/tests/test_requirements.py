import io
import uuid
import pytest
from pathlib import Path
from sqlmodel import Session, select
from app.core.db import engine
from app.modules.organizations.models import Project, ProjectRole
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.requirements.parser import parse_document_content, DocumentParserError
from app.modules.requirements.ai import extract_requirements, AIProviderError
from tests.conftest import sign_in

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"

def test_parse_markdown_brd():
    content = (FIXTURES_DIR / "shopflow_brd.md").read_bytes()
    parsed = parse_document_content("shopflow_brd.md", content)
    assert parsed["parser_version"] == "native-text-1.0"
    assert parsed["sha256"] is not None
    assert "AC-05" in parsed["text"]
    assert "Free Delivery Threshold" in parsed["text"]
    assert len(parsed["provenance"]["sections"]) > 4
    assert len(parsed["security_flags"]) == 0

def test_parse_pdf_brd():
    content = (FIXTURES_DIR / "shopflow_brd.pdf").read_bytes()
    parsed = parse_document_content("shopflow_brd.pdf", content)
    assert parsed["parser_version"] == "pypdf-docling-pipeline-1.0"
    assert parsed["page_count"] >= 1
    assert "AC-05" in parsed["text"]
    assert len(parsed["provenance"]["pages"]) >= 1

def test_parse_docx_brd():
    content = (FIXTURES_DIR / "shopflow_brd.docx").read_bytes()
    parsed = parse_document_content("shopflow_brd.docx", content)
    assert parsed["parser_version"] == "docx-docling-pipeline-1.0"
    assert "AC-05" in parsed["text"]
    assert len(parsed["provenance"]["paragraphs"]) > 10

def test_security_prompt_injection_flagged():
    content = (FIXTURES_DIR / "ambiguous_brd.md").read_bytes()
    parsed = parse_document_content("ambiguous_brd.md", content)
    assert len(parsed["security_flags"]) > 0
    flag_text = " ".join(parsed["security_flags"])
    assert "Prompt injection" in flag_text or "untrusted instruction" in flag_text

def test_unsupported_file_extension():
    with pytest.raises(DocumentParserError) as exc:
        parse_document_content("evil.exe", b"malicious binary")
    assert "Unsupported file extension" in str(exc.value)

def test_ai_fixture_extraction_shopflow():
    text = (FIXTURES_DIR / "shopflow_brd.md").read_text(encoding="utf-8")
    result = extract_requirements(text, mode="fixture")
    assert len(result.criteria) >= 13
    keys = [c.key for c in result.criteria]
    assert any("AC-05" in k for k in keys) or any("delivery" in c.criterion_text.lower() for c in result.criteria)
    
    # Check delivery free threshold criterion properties
    ac_delivery = next((c for c in result.criteria if "1000" in c.criterion_text or "delivery" in c.title.lower()), result.criteria[0])
    assert ac_delivery.is_mandatory is True
    assert ac_delivery.ambiguity == "clear"

def test_ai_fixture_extraction_ambiguous():
    text = (FIXTURES_DIR / "ambiguous_brd.md").read_text(encoding="utf-8")
    result = extract_requirements(text, mode="fixture")
    assert len(result.criteria) == 4
    ac_x1 = next(c for c in result.criteria if c.key == "AC-X1")
    assert ac_x1.ambiguity == "ambiguous"
    assert ac_x1.missing_details is not None

    ac_x3 = next(c for c in result.criteria if c.key == "AC-X3")
    assert ac_x3.ambiguity == "contradictory"

def test_live_ai_unconfigured_error():
    text = "Simple requirement statement"
    with pytest.raises(Exception) as exc:
        extract_requirements(text, mode="live", provider="openai")
    assert "Live AI provider" in str(exc.value)

def test_arbitrary_brd_nlp_extraction():
    arbitrary_text = """
    # Hospital Patient Admission System BRD
    ## Section 1: Patient Triage
    - The triage nurse must record patient vitals including heart rate, BP, and temperature within 5 minutes of arrival.
    - If systolic blood pressure is strictly greater than 180 mmHg, the system must trigger an immediate Code Red alert.
    - System should be intuitive and pleasant for emergency staff.
    ## Section 2: Bed Allocation
    - Admitted patients shall be assigned an available bed in the target ward.
    """
    result = extract_requirements(arbitrary_text, mode="fixture")
    assert result.mode == "nlp_heuristic"
    assert len(result.criteria) >= 3
    # Check that clear and ambiguous criteria were detected
    ambig_item = next((c for c in result.criteria if "intuitive and pleasant" in c.criterion_text.lower()), None)
    assert ambig_item is not None
    assert ambig_item.ambiguity == "ambiguous"
    assert ambig_item.is_mandatory is False

    mandatory_item = next((c for c in result.criteria if "code red" in c.criterion_text.lower()), None)
    assert mandatory_item is not None
    assert mandatory_item.is_mandatory is True
    assert mandatory_item.ambiguity == "clear"

def test_ba_review_workflow(client, identities):
    # Admin signs in and assigns BA role
    sign_in(client, identities, "admin")
    with Session(engine) as db:
        db.add(ProjectRole(project_id=uuid.UUID(identities["project"]), user_id=uuid.UUID(identities["admin"]["id"]), role="ba"))
        db.commit()

    # Upload document
    pdf_bytes = (FIXTURES_DIR / "shopflow_brd.pdf").read_bytes()
    upload_resp = client.post(
        f"/api/v1/projects/{identities['project']}/documents/upload",
        files={"file": ("shopflow_brd.pdf", pdf_bytes, "application/pdf")}
    )
    assert upload_resp.status_code == 201
    doc_id = upload_resp.json()["id"]

    # Verify document detail
    doc_resp = client.get(f"/api/v1/projects/{identities['project']}/documents/{doc_id}")
    assert doc_resp.status_code == 200
    assert doc_resp.json()["status"] == "parsed"

    # Run extraction
    extract_resp = client.post(f"/api/v1/projects/{identities['project']}/documents/{doc_id}/extract?mode=fixture")
    assert extract_resp.status_code == 200
    criteria = extract_resp.json()
    assert len(criteria) >= 10

    # Initial coverage before review
    cov_resp = client.get(f"/api/v1/projects/{identities['project']}/documents/{doc_id}/coverage")
    assert cov_resp.status_code == 200
    assert cov_resp.json()["is_ready_for_cycle"] is False
    assert cov_resp.json()["approved_count"] == 0

    # Review all criteria
    for crit in criteria:
        update_resp = client.put(
            f"/api/v1/projects/{identities['project']}/criteria/{crit['id']}",
            json={"status": "approved", "ambiguity": "clear"}
        )
        assert update_resp.status_code == 200

    # Coverage after review
    cov_resp2 = client.get(f"/api/v1/projects/{identities['project']}/documents/{doc_id}/coverage")
    assert cov_resp2.json()["is_ready_for_cycle"] is True
    assert cov_resp2.json()["approved_count"] == len(criteria)
    assert cov_resp2.json()["mandatory_approved_percentage"] == 100.0

    # Approve document version
    approve_resp = client.post(f"/api/v1/projects/{identities['project']}/documents/{doc_id}/approve")
    assert approve_resp.status_code == 200
    version_data = approve_resp.json()
    assert version_data["is_approved"] is True
    assert version_data["version_number"] == 1
    assert len(version_data["criteria_snapshot"]) == len(criteria)

def test_tenant_and_role_boundaries_requirements(client, identities):
    # Tester cannot upload or review
    sign_in(client, identities, "tester")
    pdf_bytes = (FIXTURES_DIR / "shopflow_brd.pdf").read_bytes()
    upload_resp = client.post(
        f"/api/v1/projects/{identities['project']}/documents/upload",
        files={"file": ("shopflow_brd.pdf", pdf_bytes, "application/pdf")}
    )
    assert upload_resp.status_code == 403

    # Observer cannot access private project
    sign_in(client, identities, "observer")
    doc_resp = client.get(f"/api/v1/projects/{identities['private']}/documents")
    assert doc_resp.status_code == 404
