"""Deterministic checklist review decisions, assurance governance, and immutable publication."""
import ast
import hashlib
import json
import re
import uuid

from fastapi import HTTPException
from sqlmodel import select

from app.modules.evidence.engine import evaluate_predicate_string
from app.modules.organizations.models import AuditEvent, Project, ProjectRole
from app.modules.organizations.policy import (
    ASSURANCE_LEVELS,
    ASSURANCE_TIER_RANK,
    effective_minimum_for_item,
    get_organization_uat_policy,
)
from app.modules.releases.models import ChecklistItem, ChecklistVersion, ReleaseCycle, utc_now
from app.modules.requirements.models import AcceptanceCriterion, DocumentVersion
from app.modules.requirements.service import record_decision, reject_decision

REVIEW_FIELDS = {
    'activated', 'approved_by', 'approved_at', 'review_status', 'reviewed_by',
    'reviewed_at', 'review_note', 'review_digest', 'instrumentation_confirmed',
    'assurance_reduction_approved_by', 'assurance_reduction_approved_at',
}

PROTECTED_ASSURANCE_FIELDS = {
    'proposed_assurance_level', 'assurance_justification',
    'assurance_changed_by', 'assurance_changed_at',
    'min_assurance_level',
}

GENERIC_L3_EVENTS = {
    'click', 'input', 'change', 'submit', 'focus', 'blur',
    'page_view', 'dom_event', 'user.action', 'browser.event', 'action', 'event',
}

MIN_JUSTIFICATION_LEN = 10


def item_content(item):
    return {
        **item.model_dump(mode='json', exclude={'id', 'checklist_version_id', 'created_at'}),
        'verification_rule': {
            key: value for key, value in (item.verification_rule or {}).items()
            if key not in REVIEW_FIELDS
        },
    }


def content_digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    ).hexdigest()


def rule_digest(item):
    return content_digest(item_content(item))


def lock_release(db, release_id):
    cycle = db.exec(
        select(ReleaseCycle).where(ReleaseCycle.id == release_id).with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if not cycle:
        raise HTTPException(404, 'Release cycle not found')
    return cycle


def resolve_proposed_assurance_level(db, item) -> str:
    """Resolve the immutable baseline assurance level originally proposed for an item."""
    if db is not None:
        first_change = db.exec(
            select(AuditEvent)
            .where(
                AuditEvent.action == 'assurance_level_changed',
                AuditEvent.object_id == str(item.id),
            )
            .order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
        ).first()
        if first_change and isinstance(first_change.details, dict):
            prop = first_change.details.get('proposed_level') or first_change.details.get('from_level')
            if prop in ASSURANCE_LEVELS:
                return prop
    rule_prop = (item.verification_rule or {}).get('proposed_assurance_level')
    if rule_prop in ASSURANCE_LEVELS:
        return rule_prop
    return item.min_assurance_level if item.min_assurance_level in ASSURANCE_LEVELS else 'L4'


def batch_resolve_proposed_assurance_levels(db, items) -> dict[uuid.UUID, str]:
    """Batch-resolve baseline proposed assurance levels for checklist items in one query."""
    if not items:
        return {}
    first_events_by_id: dict[str, AuditEvent] = {}
    if db is not None:
        item_ids = [str(it.id) for it in items]
        events = db.exec(
            select(AuditEvent)
            .where(
                AuditEvent.action == 'assurance_level_changed',
                AuditEvent.object_id.in_(item_ids),
            )
            .order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
        ).all()
        for ev in events:
            if ev.object_id not in first_events_by_id:
                first_events_by_id[ev.object_id] = ev

    result: dict[uuid.UUID, str] = {}
    for item in items:
        ev = first_events_by_id.get(str(item.id))
        if ev and isinstance(ev.details, dict):
            prop = ev.details.get('proposed_level') or ev.details.get('from_level')
            if prop in ASSURANCE_LEVELS:
                result[item.id] = prop
                continue
        rule_prop = (item.verification_rule or {}).get('proposed_assurance_level')
        if rule_prop in ASSURANCE_LEVELS:
            result[item.id] = rule_prop
        elif item.min_assurance_level in ASSURANCE_LEVELS:
            result[item.id] = item.min_assurance_level
        else:
            result[item.id] = 'L4'
    return result


def _baseline_provenance(db, cycle, item, old_rule) -> dict:
    """Collect original BRD provenance fields from prior rule or approved baseline."""
    prov = {}
    old_prov = (old_rule or {}).get('provenance')
    if isinstance(old_prov, dict):
        prov.update(old_prov)
    if db is not None and cycle is not None:
        if cycle.document_version_id and (not prov.get('source_location') or not prov.get('source_excerpt')):
            doc_ver = db.get(DocumentVersion, cycle.document_version_id)
            if doc_ver and isinstance(doc_ver.criteria_snapshot, list):
                match = next((c for c in doc_ver.criteria_snapshot if isinstance(c, dict) and c.get('key') == item.criterion_key), None)
                if match:
                    prov.setdefault('criterion_key', item.criterion_key)
                    if match.get('source_location'):
                        prov.setdefault('source_location', match['source_location'])
                    if match.get('source_excerpt'):
                        prov.setdefault('source_excerpt', match['source_excerpt'])
                    if match.get('criterion_text'):
                        prov.setdefault('requirement_text', match['criterion_text'])
        if item.criterion_id and (not prov.get('source_location') or not prov.get('source_excerpt')):
            crit = db.get(AcceptanceCriterion, item.criterion_id)
            if crit:
                prov.setdefault('criterion_key', crit.key)
                prov.setdefault('source_location', crit.source_location)
                prov.setdefault('source_excerpt', crit.source_excerpt)
                prov.setdefault('requirement_text', crit.criterion_text)
    if 'criterion_key' not in prov and item.criterion_key:
        prov['criterion_key'] = item.criterion_key
    return prov


def _merge_preserved_provenance(db, cycle, item, submitted_rule, old_rule):
    """Preserve original BRD provenance fields when saving updated verification rule JSON."""
    base_prov = _baseline_provenance(db, cycle, item, old_rule)
    submitted_prov = (submitted_rule or {}).get('provenance')
    if not submitted_prov:
        return base_prov if any(k in base_prov for k in ('source_location', 'source_excerpt', 'requirement_text', 'kind')) else None
    if isinstance(submitted_prov, dict):
        merged = dict(submitted_prov)
        for field in ('criterion_key', 'source_location', 'source_excerpt', 'requirement_text'):
            val = merged.get(field)
            if (not isinstance(val, str) or not val.strip() or val.strip().startswith('<preserve')) and base_prov.get(field):
                merged[field] = base_prov[field]
        return merged
    if isinstance(submitted_prov, str):
        if any(base_prov.get(f) for f in ('source_location', 'source_excerpt', 'requirement_text')):
            return {**base_prov, 'kind': submitted_prov.strip()}
        return submitted_prov.strip()
    return submitted_prov


def rule_validation_errors(
    item,
    project,
    instrumentation_confirmed=False,
    db=None,
    cycle=None,
    confirm_assurance_reduction=False,
    require_reduction_confirmation=False,
    proposed_level=None,
    org_policy=None,
):
    errors = []
    rule = item.verification_rule or {}
    if not all((
        item.title.strip(), item.purpose.strip(), item.preconditions.strip(),
        item.steps, all(isinstance(s, str) and s.strip() for s in item.steps),
        item.expected_outcome.strip(), item.boundary_case,
    )):
        errors.append('Scenario, preconditions, steps, outcome and boundaries must be complete.')
    if item.min_assurance_level not in {'L1', 'L2', 'L3', 'L4'}:
        errors.append('Unsupported assurance level.')
    if not rule.get('provenance'):
        errors.append('Rule provenance is required.')

    if project is not None and (org_policy is not None or db is not None):
        policy = org_policy if org_policy is not None else get_organization_uat_policy(db, project.organization_id)
        policy_min = effective_minimum_for_item(policy, item.is_mandatory)
        if ASSURANCE_TIER_RANK.get(item.min_assurance_level, 0) < ASSURANCE_TIER_RANK.get(policy_min, 2):
            errors.append(
                f"Organization UAT policy requires at least {policy_min} assurance for "
                f"{'mandatory' if item.is_mandatory else 'optional'} criteria."
            )
        resolved_proposed = proposed_level if proposed_level is not None else resolve_proposed_assurance_level(db, item)
        if ASSURANCE_TIER_RANK.get(item.min_assurance_level, 0) < ASSURANCE_TIER_RANK.get(resolved_proposed, 4):
            justification = (rule.get('assurance_justification') or '').strip()
            if len(justification) < MIN_JUSTIFICATION_LEN:
                errors.append(
                    f"Reducing assurance from {resolved_proposed} to {item.min_assurance_level} requires an explicit justification."
                )
            elif require_reduction_confirmation and not confirm_assurance_reduction:
                errors.append(
                    f"Reducing assurance from {resolved_proposed} to {item.min_assurance_level} requires explicit approval confirmation."
                )

    if item.min_assurance_level == 'L4':
        if not project or not project.backend_signing_secret or not instrumentation_confirmed:
            errors.append('L4 requires a configured backend signing channel and explicit confirmation of implemented instrumentation.')
        attributes = rule.get('required_attributes')
        if not rule.get('trusted_event') or not isinstance(attributes, list) or not attributes:
            errors.append('L4 requires backend event names and required event attributes.')
        predicate = rule.get('predicate', '')
        try:
            expression = ast.parse(re.sub(r'\b(AND|OR)\b', lambda m: m[0].lower(), predicate), mode='eval')
            allowed = (
                ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.Compare, ast.Name, ast.Load,
                ast.Constant, ast.Eq, ast.NotEq, ast.Gt, ast.GtE, ast.Lt, ast.LtE,
                ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.UnaryOp, ast.USub,
            )
            if any(not isinstance(node, allowed) for node in ast.walk(expression)):
                raise ValueError('Unsupported predicate operation')
            fields = {node.id for node in ast.walk(expression) if isinstance(node, ast.Name)} - {'true', 'false', 'True', 'False'}
            if not fields or not fields.issubset(set(attributes or [])):
                raise ValueError('Every predicate attribute must be declared')
        except (ValueError, SyntaxError, TypeError):
            errors.append('Predicate must use supported comparisons and declared event attributes.')
        cases = rule.get('boundary_cases', [])
        if not isinstance(cases, list) or len(cases) < 2 or {c.get('expected') for c in cases if isinstance(c, dict)} != {True, False}:
            errors.append('Include positive and negative boundary cases with expected boolean outcomes.')
        else:
            for case in cases:
                try:
                    if not isinstance(case.get('payload'), dict) or evaluate_predicate_string(predicate, case['payload']) != case['expected']:
                        errors.append('A boundary case does not match the deterministic predicate.')
                except (ValueError, TypeError, ZeroDivisionError):
                    errors.append('A boundary case cannot be evaluated.')
    elif item.min_assurance_level == 'L3':
        event_name = (rule.get('event') or '').strip() if isinstance(rule.get('event'), str) else ''
        if not event_name:
            errors.append('L3 requires the expected browser event.')
        elif event_name.lower() in GENERIC_L3_EVENTS:
            errors.append('L3 requires a workflow-relevant browser interaction event rather than a generic DOM ping.')
        if rule.get('human_verification_required') is False:
            errors.append('L3 assurance requires explicit human verification and cannot bypass tester attestation.')
    elif item.min_assurance_level == 'L2' and not rule.get('artifact'):
        errors.append('L2 requires the expected reviewable artifact.')
    elif item.min_assurance_level == 'L1':
        if item.is_mandatory:
            errors.append('Mandatory checklist criteria cannot use L1 self-reported assurance.')
        if not rule.get('self_report'):
            errors.append('L1 requires an explicit self-report policy.')
    return errors


def reviewed(item):
    rule = item.verification_rule or {}
    return (
        rule.get('review_status') == 'approved'
        and rule.get('activated') is True
        and rule.get('review_digest') == rule_digest(item)
        and bool(rule.get('reviewed_by'))
    )


def _check_reduction_approver_authority(db, cycle, actor_id):
    project = db.get(Project, cycle.project_id)
    if not project:
        return
    org_policy = get_organization_uat_policy(db, project.organization_id)
    if not org_policy.get('reduction_requires_owner_approval'):
        return
    from app.modules.organizations.models import Membership
    m = db.exec(
        select(Membership).where(
            Membership.organization_id == project.organization_id,
            Membership.user_id == actor_id,
            Membership.active == True,
        )
    ).first()
    if m and m.is_admin:
        return
    owner_role = db.exec(
        select(ProjectRole).where(
            ProjectRole.project_id == project.id,
            ProjectRole.user_id == actor_id,
            ProjectRole.role == 'owner',
        )
    ).first()
    if not owner_role:
        reject_decision(
            db, 'rule_review_rejected', actor_id, cycle, 403,
            'Organization UAT policy requires Business Owner or Organization Admin approval to reduce assurance.',
        )


def _apply_assurance_change(db, cycle, item, user_id, target_level, justification):
    """Validate and apply an assurance tier transition on an unpublished checklist item."""
    if target_level not in ASSURANCE_LEVELS:
        reject_decision(db, 'assurance_level_change_rejected', user_id, cycle, 422, 'Unsupported assurance level.', item.id)

    project = db.get(Project, cycle.project_id)
    org_policy = get_organization_uat_policy(db, project.organization_id) if project else {}
    policy_min = effective_minimum_for_item(org_policy, item.is_mandatory)
    if ASSURANCE_TIER_RANK[target_level] < ASSURANCE_TIER_RANK[policy_min]:
        reject_decision(
            db, 'assurance_level_change_rejected', user_id, cycle, 422,
            f"Organization UAT policy requires at least {policy_min} assurance for "
            f"{'mandatory' if item.is_mandatory else 'optional'} criteria.",
            item.id,
        )

    proposed_level = resolve_proposed_assurance_level(db, item)
    old_level = item.min_assurance_level
    is_reduction_from_proposed = ASSURANCE_TIER_RANK[target_level] < ASSURANCE_TIER_RANK[proposed_level]
    clean_justification = (justification or '').strip()

    if is_reduction_from_proposed and len(clean_justification) < MIN_JUSTIFICATION_LEN:
        reject_decision(
            db, 'assurance_level_change_rejected', user_id, cycle, 422,
            f"Reducing assurance from {proposed_level} to {target_level} requires an explicit justification "
            f"(at least {MIN_JUSTIFICATION_LEN} characters).",
            item.id,
        )

    old_rule = item.verification_rule or {}
    metadata = {
        'proposed_assurance_level': proposed_level,
        'assurance_justification': clean_justification if is_reduction_from_proposed else None,
        'assurance_changed_by': str(user_id) if target_level != old_level else old_rule.get('assurance_changed_by'),
        'assurance_changed_at': utc_now().isoformat() if target_level != old_level else old_rule.get('assurance_changed_at'),
    }

    if target_level != old_level:
        item.min_assurance_level = target_level
        record_decision(
            db, 'assurance_level_changed', user_id, cycle, item.id,
            criterion_key=item.criterion_key,
            from_level=old_level,
            to_level=target_level,
            proposed_level=proposed_level,
            is_reduction=is_reduction_from_proposed,
            justification=clean_justification if is_reduction_from_proposed else '',
            is_mandatory=item.is_mandatory,
        )
    elif is_reduction_from_proposed and clean_justification != (old_rule.get('assurance_justification') or '').strip():
        metadata['assurance_changed_by'] = str(user_id)
        metadata['assurance_changed_at'] = utc_now().isoformat()

    return metadata, (target_level != old_level)


def review_rule(
    db,
    release_id,
    item_id,
    user_id,
    decision,
    expected_digest,
    note='',
    confirm_instrumentation=False,
    confirm_assurance_reduction=False,
):
    cycle = lock_release(db, release_id)
    item = db.get(ChecklistItem, item_id)
    version = db.get(ChecklistVersion, item.checklist_version_id) if item else None
    if not item or not version or version.release_id != cycle.id:
        raise HTTPException(404, 'Checklist item not found in this release')
    db.refresh(item)
    if cycle.status in {'approved', 'superseded', 'rejected'} or version.is_published:
        reject_decision(db, 'rule_review_rejected', user_id, cycle, 409, 'Published checklists and closed releases are immutable; create a draft revision.', item.id)
    digest = rule_digest(item)
    if expected_digest != digest:
        reject_decision(db, 'rule_review_rejected', user_id, cycle, 409, 'Rule changed since review. Reload and inspect the current version.', item.id)
    if decision not in {'approved', 'rejected'}:
        reject_decision(db, 'rule_review_rejected', user_id, cycle, 422, 'Choose an explicit approve or reject decision.', item.id)

    proposed_level = resolve_proposed_assurance_level(db, item)
    is_reduced = ASSURANCE_TIER_RANK.get(item.min_assurance_level, 0) < ASSURANCE_TIER_RANK.get(proposed_level, 4)

    if decision == 'approved':
        if is_reduced:
            _check_reduction_approver_authority(db, cycle, user_id)
        project = db.get(Project, cycle.project_id)
        errors = rule_validation_errors(
            item,
            project,
            instrumentation_confirmed=confirm_instrumentation,
            db=db,
            cycle=cycle,
            confirm_assurance_reduction=confirm_assurance_reduction,
            require_reduction_confirmation=True,
        )
        if errors:
            reject_decision(db, 'rule_review_rejected', user_id, cycle, 422, ' '.join(errors), item.id)

    updated_rule = {
        **(item.verification_rule or {}),
        'proposed_assurance_level': proposed_level,
        'activated': decision == 'approved',
        'review_status': decision,
        'review_digest': digest,
        'reviewed_by': str(user_id),
        'reviewed_at': utc_now().isoformat(),
        'review_note': note,
        'instrumentation_confirmed': bool(confirm_instrumentation),
        'approved_by': str(user_id) if decision == 'approved' else None,
        'assurance_reduction_approved_by': str(user_id) if (decision == 'approved' and is_reduced) else None,
        'assurance_reduction_approved_at': utc_now().isoformat() if (decision == 'approved' and is_reduced) else None,
    }
    item.verification_rule = updated_rule
    db.add(item)
    record_decision(
        db, 'verification_rule_reviewed', user_id, cycle, item.id,
        result=decision, digest=digest, review_note=note,
        min_assurance_level=item.min_assurance_level,
        proposed_assurance_level=proposed_level,
        assurance_reduced=is_reduced,
    )
    db.commit()
    db.refresh(item)
    return item


def update_rule_draft(
    db,
    release_id,
    item_id,
    user_id,
    expected_digest,
    rule=None,
    min_assurance_level=None,
    assurance_justification=None,
):
    cycle = lock_release(db, release_id)
    item = db.get(ChecklistItem, item_id)
    version = db.get(ChecklistVersion, item.checklist_version_id) if item else None
    if not item or not version or version.release_id != cycle.id:
        raise HTTPException(404, 'Checklist item not found in this release')
    db.refresh(item)
    if version.is_published or cycle.status in {'approved', 'superseded', 'rejected'}:
        reject_decision(db, 'rule_edit_rejected', user_id, cycle, 409, 'Published checklist content is immutable. Create a draft revision.', item.id)
    if expected_digest != rule_digest(item):
        reject_decision(db, 'rule_edit_rejected', user_id, cycle, 409, 'Rule changed. Reload before saving.', item.id)

    old_rule = dict(item.verification_rule or {})
    proposed_level = resolve_proposed_assurance_level(db, item)
    target_level = min_assurance_level or item.min_assurance_level

    assurance_meta = {
        'proposed_assurance_level': proposed_level,
        'assurance_justification': old_rule.get('assurance_justification'),
        'assurance_changed_by': old_rule.get('assurance_changed_by'),
        'assurance_changed_at': old_rule.get('assurance_changed_at'),
    }
    level_changed = False
    if min_assurance_level is not None or assurance_justification is not None:
        effective_justification = (
            assurance_justification if assurance_justification is not None else old_rule.get('assurance_justification')
        )
        assurance_meta, level_changed = _apply_assurance_change(
            db, cycle, item, user_id, target_level, effective_justification
        )

    source_rule = rule if isinstance(rule, dict) else old_rule
    sanitized_rule = {
        key: value for key, value in source_rule.items()
        if key not in REVIEW_FIELDS and key not in PROTECTED_ASSURANCE_FIELDS
    }
    preserved_prov = _merge_preserved_provenance(db, cycle, item, source_rule, old_rule)
    if preserved_prov is not None:
        sanitized_rule['provenance'] = preserved_prov

    merged_rule = {
        **sanitized_rule,
        **{k: v for k, v in assurance_meta.items() if v is not None},
        'version': int(old_rule.get('version', 1)) + 1,
        'activated': False,
        'requires_ba_review': True,
        'review_status': 'pending',
    }
    item.verification_rule = merged_rule
    db.add(item)
    record_decision(
        db, 'verification_rule_updated', user_id, cycle, item.id,
        result='review_required', digest=rule_digest(item),
        min_assurance_level=item.min_assurance_level,
        assurance_level_changed=level_changed,
    )
    db.commit()
    db.refresh(item)
    return item


def publish_reviewed_checklist(db, release_id, user_id):
    cycle = lock_release(db, release_id)
    version = db.exec(
        select(ChecklistVersion).where(ChecklistVersion.release_id == cycle.id)
        .order_by(ChecklistVersion.version_number.desc())
    ).first()
    if not version:
        raise HTTPException(400, 'No checklist generated for release cycle')
    if cycle.status in {'approved', 'superseded', 'rejected'} or version.is_published:
        reject_decision(db, 'checklist_publication_rejected', user_id, cycle, 409, 'Published checklists and closed releases cannot be republished.')
    items = db.exec(
        select(ChecklistItem).where(ChecklistItem.checklist_version_id == version.id)
        .order_by(ChecklistItem.criterion_key, ChecklistItem.id)
    ).all()
    pending = [item.criterion_key for item in items if not reviewed(item)]
    if not items or pending:
        reject_decision(
            db, 'checklist_publication_rejected', user_id, cycle, 400,
            'Cannot publish checklist: verification rules require Business Analyst review and explicit approval before publication (' + ', '.join(pending) + ').',
        )
    version.items_snapshot = [item.model_dump(mode='json') for item in items]
    version.content_digest = content_digest(version.items_snapshot)
    version.is_published = True
    version.published_by = user_id
    version.published_at = utc_now()
    cycle.status = 'active'
    cycle.updated_at = utc_now()
    db.add_all([version, cycle])
    record_decision(
        db, 'checklist_published', user_id, cycle, version.id,
        result='accepted', content_digest=version.content_digest,
    )
    db.commit()
    db.refresh(version)
    return version


def revise_checklist(db, release_id, user_id):
    cycle = lock_release(db, release_id)
    version = db.exec(
        select(ChecklistVersion).where(ChecklistVersion.release_id == cycle.id)
        .order_by(ChecklistVersion.version_number.desc())
    ).first()
    if not version or not version.is_published or cycle.status in {'approved', 'superseded', 'rejected'}:
        reject_decision(db, 'checklist_revision_rejected', user_id, cycle, 409, 'Revision requires a published checklist on an open release.')
    revision = ChecklistVersion(release_id=cycle.id, version_number=version.version_number + 1)
    db.add(revision)
    db.flush()
    for old in db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == version.id)).all():
        proposed = resolve_proposed_assurance_level(db, old)
        values = old.model_dump(exclude={'id', 'checklist_version_id', 'created_at'})
        values['verification_rule'] = {
            **{k: v for k, v in (old.verification_rule or {}).items() if k not in REVIEW_FIELDS},
            'proposed_assurance_level': proposed,
            'activated': False,
            'review_status': 'pending',
            'requires_ba_review': True,
        }
        db.add(ChecklistItem(**values, checklist_version_id=revision.id))
    record_decision(
        db, 'checklist_revision_created', user_id, cycle, revision.id,
        result='draft', parent_version_id=str(version.id),
    )
    db.commit()
    db.refresh(revision)
    return revision
