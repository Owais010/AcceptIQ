"""Retain removed assignments and their evidence; enforce uniqueness only for active rows."""
from alembic import op
import sqlalchemy as sa
revision = 'e5f6a7b8c9d0'
down_revision = 'd4e5f6a7b8c9'
branch_labels = None
depends_on = None

def upgrade():
    op.drop_constraint('unique_release_item_tester', 'assignment', type_='unique')
    op.create_index('unique_active_release_item_tester', 'assignment', ['release_id','item_id','tester_id'],
                    unique=True, postgresql_where=sa.text("status <> 'removed'"))

def downgrade():
    # A downgrade with retained historical duplicates must be resolved explicitly, never delete history.
    op.drop_index('unique_active_release_item_tester', table_name='assignment')
    op.create_unique_constraint('unique_release_item_tester', 'assignment', ['release_id','item_id','tester_id'])
