"""One eligibility policy for selection, assignment, execution and readiness."""
from sqlmodel import select
from fastapi import HTTPException
from app.models import User
from app.modules.organizations.models import Project, Membership, ProjectRole
from app.modules.releases.models import Assignment, ReleaseCycle


def eligible_tester(db, project_id, user_id):
    return db.exec(select(User).join(Membership, Membership.user_id == User.id)
        .join(Project, Project.organization_id == Membership.organization_id)
        .join(ProjectRole, (ProjectRole.project_id == Project.id) & (ProjectRole.user_id == User.id))
        .where(Project.id == project_id, User.id == user_id, User.is_active.is_(True),
               Membership.active.is_(True), ProjectRole.role == 'tester')).first() is not None


def eligible_tester_ids_for_project(db, project_id, user_ids):
    """Return subset of user_ids eligible as active testers on the project in one query."""
    unique_ids = list({uid for uid in user_ids if uid is not None})
    if not unique_ids:
        return set()
    rows = db.exec(
        select(User.id)
        .join(Membership, Membership.user_id == User.id)
        .join(Project, Project.organization_id == Membership.organization_id)
        .join(ProjectRole, (ProjectRole.project_id == Project.id) & (ProjectRole.user_id == User.id))
        .where(
            Project.id == project_id,
            User.id.in_(unique_ids),
            User.is_active.is_(True),
            Membership.active.is_(True),
            ProjectRole.role == 'tester',
        )
    ).all()
    return set(rows)


def require_eligible_tester(db, project_id, user_id):
    if not eligible_tester(db, project_id, user_id):
        raise HTTPException(403, 'Assignee must be an active organization member with the tester role on this project.')


def require_execution_eligibility(db, assignment, tester_id, cycle):
    if not assignment or not cycle or assignment.status == 'removed' or assignment.tester_id != tester_id:
        raise HTTPException(403, 'This execution no longer belongs to an active tester assignment.')
    require_eligible_tester(db, cycle.project_id, tester_id)
    if cycle.status in {'approved','superseded','rejected'}:
        raise HTTPException(409, 'Execution is unavailable on a closed release.')


def change_assignment(db, release_id, assignment_id, actor_id, tester_id=None):
    from app.modules.releases.governance import lock_release
    from app.modules.requirements.service import reject_decision, record_decision
    cycle = lock_release(db, release_id)
    assignment = db.get(Assignment, assignment_id)
    if not assignment or assignment.release_id != cycle.id or assignment.status == 'removed':
        raise HTTPException(404, 'Active assignment not found')
    db.refresh(assignment)
    if cycle.status in {'approved','superseded','rejected'}:
        reject_decision(db, 'assignment_change_rejected', actor_id, cycle, 409, 'Assignments on a closed release are immutable.', assignment.id)
    if tester_id is not None:
        if tester_id == assignment.tester_id:
            return assignment
        if not eligible_tester(db, cycle.project_id, tester_id):
            reject_decision(db, 'assignment_rejected', actor_id, cycle, 403,
                            'New assignee must be an active organization member with the tester role on this project.', assignment.id)
        duplicate = db.exec(select(Assignment).where(Assignment.release_id == cycle.id,
            Assignment.item_id == assignment.item_id, Assignment.tester_id == tester_id, Assignment.status != 'removed')).first()
        if duplicate:
            reject_decision(db, 'assignment_change_rejected', actor_id, cycle, 409, 'The new tester already has an active assignment for this item.', assignment.id)
    before = assignment.model_dump(mode='json')
    assignment.status = 'removed'
    db.add(assignment); db.flush()
    replacement = None
    if tester_id is not None:
        replacement = Assignment(release_id=cycle.id, item_id=assignment.item_id, tester_id=tester_id,
                                 is_required=assignment.is_required)
        db.add(replacement)
    record_decision(db, 'tester.reassigned' if replacement else 'tester.unassigned', actor_id, cycle,
        assignment.id, result='accepted', before=before, release_id=str(cycle.id),
        replacement_assignment_id=str(replacement.id) if replacement else None,
        new_tester_id=str(tester_id) if tester_id else None)
    db.commit()
    if replacement: db.refresh(replacement)
    return replacement
