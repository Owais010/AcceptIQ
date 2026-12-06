"""Persist approved checklist content without modifying historical publications."""
from alembic import op
import sqlalchemy as sa
revision = 'd4e5f6a7b8c9'
down_revision = 'c3d4e5f6a7b8'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('checklistversion', sa.Column('content_digest', sa.String(64), nullable=True))
    op.add_column('checklistversion', sa.Column('items_snapshot', sa.JSON(), nullable=True))

def downgrade():
    op.drop_column('checklistversion', 'items_snapshot')
    op.drop_column('checklistversion', 'content_digest')
