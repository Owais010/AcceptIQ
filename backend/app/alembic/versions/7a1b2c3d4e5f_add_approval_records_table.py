"""Add approval records table

Revision ID: 7a1b2c3d4e5f
Revises: 6f89b21a0044
Create Date: 2026-11-25 19:05:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes

# revision identifiers, used by Alembic.
revision = '7a1b2c3d4e5f'
down_revision = '6f89b21a0044'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table(
        'approvalrecord',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('release_id', sa.Uuid(), nullable=False),
        sa.Column('approver_id', sa.Uuid(), nullable=False),
        sa.Column('action', sa.String(length=50), nullable=False),
        sa.Column('statement', sa.Text(), nullable=False),
        sa.Column('canonical_digest', sa.String(length=64), nullable=False),
        sa.Column('report_path', sa.String(length=1000), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['approver_id'], ['user.id'], ),
        sa.ForeignKeyConstraint(['release_id'], ['releasecycle.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_approvalrecord_approver_id'), 'approvalrecord', ['approver_id'], unique=False)
    op.create_index(op.f('ix_approvalrecord_canonical_digest'), 'approvalrecord', ['canonical_digest'], unique=False)
    op.create_index(op.f('ix_approvalrecord_release_id'), 'approvalrecord', ['release_id'], unique=False)

def downgrade():
    op.drop_index(op.f('ix_approvalrecord_release_id'), table_name='approvalrecord')
    op.drop_index(op.f('ix_approvalrecord_canonical_digest'), table_name='approvalrecord')
    op.drop_index(op.f('ix_approvalrecord_approver_id'), table_name='approvalrecord')
    op.drop_table('approvalrecord')
