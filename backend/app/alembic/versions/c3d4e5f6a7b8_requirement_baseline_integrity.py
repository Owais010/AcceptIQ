"""Separate source hash from approved content digest; preserve historical records."""
from alembic import op
import sqlalchemy as sa

revision = 'c3d4e5f6a7b8'
down_revision = 'b2c3d4e5f6a7'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('document', sa.Column('parent_document_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_document_parent', 'document', 'document', ['parent_document_id'], ['id'])
    op.add_column('documentversion', sa.Column('content_digest', sa.String(64), nullable=True))


def downgrade():
    op.drop_column('documentversion', 'content_digest')
    op.drop_constraint('fk_document_parent', 'document', type_='foreignkey')
    op.drop_column('document', 'parent_document_id')
