"""Add issues and reminders tables

Revision ID: 6f89b21a0044
Revises: 15560d3b825c
Create Date: 2026-11-25 19:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes

# revision identifiers, used by Alembic.
revision = '6f89b21a0044'
down_revision = '15560d3b825c'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table(
        'issuerecord',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('release_id', sa.Uuid(), nullable=False),
        sa.Column('item_id', sa.Uuid(), nullable=True),
        sa.Column('assignment_id', sa.Uuid(), nullable=True),
        sa.Column('session_id', sa.Uuid(), nullable=True),
        sa.Column('reporter_id', sa.Uuid(), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('severity', sa.String(length=50), nullable=False),
        sa.Column('status', sa.String(length=50), nullable=False),
        sa.Column('external_system', sa.String(length=50), nullable=False),
        sa.Column('external_key', sa.String(length=100), nullable=True),
        sa.Column('external_url', sa.String(length=500), nullable=True),
        sa.Column('sync_attempts', sa.Integer(), nullable=False),
        sa.Column('last_sync_error', sa.Text(), nullable=True),
        sa.Column('sync_metadata', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['assignment_id'], ['assignment.id'], ),
        sa.ForeignKeyConstraint(['item_id'], ['checklistitem.id'], ),
        sa.ForeignKeyConstraint(['release_id'], ['releasecycle.id'], ),
        sa.ForeignKeyConstraint(['reporter_id'], ['user.id'], ),
        sa.ForeignKeyConstraint(['session_id'], ['executionsession.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_issuerecord_assignment_id'), 'issuerecord', ['assignment_id'], unique=False)
    op.create_index(op.f('ix_issuerecord_external_key'), 'issuerecord', ['external_key'], unique=False)
    op.create_index(op.f('ix_issuerecord_item_id'), 'issuerecord', ['item_id'], unique=False)
    op.create_index(op.f('ix_issuerecord_release_id'), 'issuerecord', ['release_id'], unique=False)
    op.create_index(op.f('ix_issuerecord_reporter_id'), 'issuerecord', ['reporter_id'], unique=False)
    op.create_index(op.f('ix_issuerecord_session_id'), 'issuerecord', ['session_id'], unique=False)

    op.create_table(
        'reminderdispatch',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('release_id', sa.Uuid(), nullable=False),
        sa.Column('recipient_id', sa.Uuid(), nullable=False),
        sa.Column('tier', sa.String(length=50), nullable=False),
        sa.Column('dispatched_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['recipient_id'], ['user.id'], ),
        sa.ForeignKeyConstraint(['release_id'], ['releasecycle.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('release_id', 'recipient_id', 'tier', name='unique_release_recipient_tier')
    )
    op.create_index(op.f('ix_reminderdispatch_recipient_id'), 'reminderdispatch', ['recipient_id'], unique=False)
    op.create_index(op.f('ix_reminderdispatch_release_id'), 'reminderdispatch', ['release_id'], unique=False)

def downgrade():
    op.drop_index(op.f('ix_reminderdispatch_release_id'), table_name='reminderdispatch')
    op.drop_index(op.f('ix_reminderdispatch_recipient_id'), table_name='reminderdispatch')
    op.drop_table('reminderdispatch')
    op.drop_index(op.f('ix_issuerecord_session_id'), table_name='issuerecord')
    op.drop_index(op.f('ix_issuerecord_reporter_id'), table_name='issuerecord')
    op.drop_index(op.f('ix_issuerecord_release_id'), table_name='issuerecord')
    op.drop_index(op.f('ix_issuerecord_item_id'), table_name='issuerecord')
    op.drop_index(op.f('ix_issuerecord_external_key'), table_name='issuerecord')
    op.drop_index(op.f('ix_issuerecord_assignment_id'), table_name='issuerecord')
    op.drop_table('issuerecord')
