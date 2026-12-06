"""V1.1 Security hardening schema updates

Revision ID: 8b2c3d4e5f6a
Revises: 7a1b2c3d4e5f
Create Date: 2026-11-25 22:30:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes

# revision identifiers, used by Alembic.
revision = '8b2c3d4e5f6a'
down_revision = '7a1b2c3d4e5f'
branch_labels = None
depends_on = None

def upgrade():
    # 1. Update executionsession table
    op.add_column('executionsession', sa.Column('launch_token_consumed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('executionsession', sa.Column('browser_token_hash', sa.String(length=64), nullable=True))
    op.create_index(op.f('ix_executionsession_browser_token_hash'), 'executionsession', ['browser_token_hash'], unique=False)

    # 2. Update project table
    op.add_column('project', sa.Column('backend_signing_secret', sa.String(length=128), nullable=True))
    op.add_column('project', sa.Column('webhook_secret', sa.String(length=128), nullable=True))

    # 3. Update approvalrecord table
    op.add_column('approvalrecord', sa.Column('version', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('approvalrecord', sa.Column('metrics_snapshot', sa.JSON(), nullable=True))

def downgrade():
    op.drop_column('approvalrecord', 'metrics_snapshot')
    op.drop_column('approvalrecord', 'version')
    op.drop_column('project', 'webhook_secret')
    op.drop_column('project', 'backend_signing_secret')
    op.drop_index(op.f('ix_executionsession_browser_token_hash'), table_name='executionsession')
    op.drop_column('executionsession', 'browser_token_hash')
    op.drop_column('executionsession', 'launch_token_consumed_at')
