"""Explicitly configure and review synthetic generic rules; never activate by flag injection."""
from sqlmodel import select
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem
from app.modules.organizations.models import Project
from app.modules.releases.governance import review_rule, rule_digest


def configure_generated_qa_rules(db, release_id):
    cycle = db.get(ReleaseCycle, release_id)
    project = db.get(Project, cycle.project_id)
    project.backend_signing_secret = 'isolated-qa-event-contract-secret'
    db.add(project)
    version = db.exec(select(ChecklistVersion).where(ChecklistVersion.release_id == release_id)
                      .order_by(ChecklistVersion.version_number.desc())).first()
    items = db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == version.id)).all()
    for item in items:
        if item.min_assurance_level == 'L4':
            # These legacy fixtures use generic criteria, with this exact generated contract.
            assert item.verification_rule['predicate'] == "status == 'completed' AND error_count == 0"
            item.verification_rule = {**item.verification_rule,
                'required_attributes': ['status', 'error_count'],
                'boundary_cases': [
                    {'payload': {'status': 'completed', 'error_count': 0}, 'expected': True},
                    {'payload': {'status': 'completed', 'error_count': 1}, 'expected': False}]}
            db.add(item)
    db.commit()
    return items


def approve_generated_qa_rules(db, release_id, reviewer_id):
    items = configure_generated_qa_rules(db, release_id)
    for item in items:
        db.refresh(item)
        review_rule(db, release_id, item.id, reviewer_id, 'approved', rule_digest(item),
                    note='Explicit synthetic QA fixture rule review', confirm_instrumentation=True)
