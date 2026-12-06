"""V1.2 Evidence, readiness, and demo fixture separation updates

Revision ID: 9c3d4e5f6a7b
Revises: 8b2c3d4e5f6a
Create Date: 2026-11-26 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '9c3d4e5f6a7b'
down_revision = '8b2c3d4e5f6a'
branch_labels = None
depends_on = None

def upgrade():
    conn = op.get_bind()
    conn.execute(sa.text("ALTER TABLE evidenceartifact ADD COLUMN IF NOT EXISTS is_reviewed BOOLEAN DEFAULT FALSE NOT NULL;"))
    conn.execute(sa.text("ALTER TABLE evidenceartifact ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMP WITH TIME ZONE;"))
    conn.execute(sa.text("ALTER TABLE evidenceartifact ADD COLUMN IF NOT EXISTS reviewed_by UUID;"))
    conn.execute(sa.text("ALTER TABLE evidenceartifact ADD COLUMN IF NOT EXISTS review_notes TEXT;"))

    conn.execute(sa.text("ALTER TABLE executionsession ADD COLUMN IF NOT EXISTS is_demo_fixture BOOLEAN DEFAULT FALSE NOT NULL;"))
    conn.execute(sa.text("ALTER TABLE releasecycle ADD COLUMN IF NOT EXISTS is_demo_fixture BOOLEAN DEFAULT FALSE NOT NULL;"))
    conn.execute(sa.text("ALTER TABLE approvalrecord ADD COLUMN IF NOT EXISTS is_demo_fixture BOOLEAN DEFAULT FALSE NOT NULL;"))

def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text("ALTER TABLE approvalrecord DROP COLUMN IF EXISTS is_demo_fixture;"))
    conn.execute(sa.text("ALTER TABLE releasecycle DROP COLUMN IF EXISTS is_demo_fixture;"))
    conn.execute(sa.text("ALTER TABLE executionsession DROP COLUMN IF EXISTS is_demo_fixture;"))
    conn.execute(sa.text("ALTER TABLE evidenceartifact DROP COLUMN IF EXISTS review_notes;"))
    conn.execute(sa.text("ALTER TABLE evidenceartifact DROP COLUMN IF EXISTS reviewed_by;"))
    conn.execute(sa.text("ALTER TABLE evidenceartifact DROP COLUMN IF EXISTS reviewed_at;"))
    conn.execute(sa.text("ALTER TABLE evidenceartifact DROP COLUMN IF EXISTS is_reviewed;"))
