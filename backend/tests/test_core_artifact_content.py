from hashlib import sha256
from pathlib import Path
from uuid import UUID
import io

from PIL import Image
from sqlmodel import Session
from app.core.db import engine
from app.modules.evidence.models import EvidenceArtifact
from tests.conftest import sign_in
from tests.test_phase02_requirements import requirement
from tests.test_phase02_rules import rule_case
from tests.test_phase03_tester_workspace import workspace_setup


def test_artifact_bytes_checked_on_preview_download_and_review(client, identities, workspace_setup):
    sign_in(client, identities, "tester")
    aid = workspace_setup["assignment_id"]
    sid = client.post(f"/api/v1/assignments/{aid}/sessions/start").json()["session"]["id"]
    buffer = io.BytesIO()
    Image.new("RGB", (120, 110), "green").save(buffer, "PNG")
    contents = buffer.getvalue()
    res = client.post(f"/api/v1/sessions/{sid}/artifacts", files={"file": ("capture.png", contents, "image/png")})
    assert res.status_code == 201, res.text
    artifact = res.json()
    assert artifact["sha256"] == sha256(contents).hexdigest()
    prefix = "/api/v1/artifacts/" + artifact["id"]
    assert client.post(prefix + "/review", json={"is_reviewed": True}).status_code == 403
    sign_in(client, identities, "owner")
    for suffix, disposition in [("/content", "attachment"), ("/content?preview=true", "inline")]:
        response = client.get(prefix + suffix)
        assert response.content == contents
        assert response.headers["Content-Disposition"].startswith(disposition)
    with Session(engine) as db:
        record = db.get(EvidenceArtifact, UUID(artifact["id"]))
        Path(record.storage_path).write_bytes(b"damaged QA test artifact")
    assert client.get(prefix + "/content").status_code == 409
    assert client.post(prefix + "/review", json={"is_reviewed": True}).status_code == 409
