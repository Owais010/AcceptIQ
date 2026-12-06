"""Add Supabase Auth and multi-tenancy fields

Revision ID: a1b2c3d4e5f6
Revises: 9c3d4e5f6a7b
Create Date: 2026-11-27 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'a1b2c3d4e5f6'
down_revision = '9c3d4e5f6a7b'
branch_labels = None
depends_on = None

def upgrade():
    conn = op.get_bind()
    conn.execute(sa.text("ALTER TABLE \"user\" ADD COLUMN IF NOT EXISTS supabase_uid VARCHAR(100);"))
    conn.execute(sa.text("CREATE UNIQUE INDEX IF NOT EXISTS ix_user_supabase_uid ON \"user\" (supabase_uid);"))
    conn.execute(sa.text("ALTER TABLE \"user\" ALTER COLUMN hashed_password DROP NOT NULL;"))
    conn.execute(sa.text("ALTER TABLE organization ADD COLUMN IF NOT EXISTS owner_id UUID REFERENCES \"user\" (id) ON DELETE SET NULL;"))

def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text("ALTER TABLE organization DROP COLUMN IF EXISTS owner_id;"))
    conn.execute(sa.text("DROP INDEX IF EXISTS ix_user_supabase_uid;"))
    conn.execute(sa.text("ALTER TABLE \"user\" DROP COLUMN IF EXISTS supabase_uid;"))
