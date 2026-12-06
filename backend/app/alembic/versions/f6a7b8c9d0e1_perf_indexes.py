"""Add performance indexes for audit log and execution session hot queries."""
from alembic import op

revision = "f6a7b8c9d0e1"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "ix_auditevent_action_object_created",
        "auditevent",
        ["action", "object_id", "created_at"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "ix_auditevent_org_created",
        "auditevent",
        ["organization_id", "created_at"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "ix_executionsession_assignment_started",
        "executionsession",
        ["assignment_id", "started_at"],
        unique=False,
        if_not_exists=True,
    )


def downgrade():
    op.drop_index("ix_executionsession_assignment_started", table_name="executionsession", if_exists=True)
    op.drop_index("ix_auditevent_org_created", table_name="auditevent", if_exists=True)
    op.drop_index("ix_auditevent_action_object_created", table_name="auditevent", if_exists=True)
