"""Add AI cache, quota ledger, and project authorization fields

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-11-27 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'b2c3d4e5f6a7'
down_revision = 'a1b2c3d4e5f6'
branch_labels = None
depends_on = None

def upgrade():
    conn = op.get_bind()

    # 1. Project external AI authorization toggle
    conn.execute(sa.text("ALTER TABLE project ADD COLUMN IF NOT EXISTS ai_processing_authorized BOOLEAN DEFAULT FALSE NOT NULL;"))

    # 2. AIExtractionCache table
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS aiextractioncache (
            id UUID PRIMARY KEY,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
            organization_id UUID NOT NULL REFERENCES organization(id) ON DELETE CASCADE,
            project_id UUID NOT NULL REFERENCES project(id) ON DELETE CASCADE,
            document_sha256 VARCHAR(64) NOT NULL,
            provider VARCHAR(32) NOT NULL,
            model VARCHAR(64) NOT NULL,
            prompt_version VARCHAR(32) NOT NULL,
            criteria_json JSONB NOT NULL,
            chunks_processed INTEGER DEFAULT 1 NOT NULL,
            total_neurons INTEGER DEFAULT 0 NOT NULL,
            total_tokens INTEGER DEFAULT 0 NOT NULL,
            CONSTRAINT uq_ai_cache_entry UNIQUE (organization_id, project_id, document_sha256, provider, model, prompt_version)
        );
    """))

    # 3. AIQuotaLedger table
    conn.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS aiquotaledger (
            id UUID PRIMARY KEY,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
            organization_id UUID NOT NULL REFERENCES organization(id) ON DELETE CASCADE,
            period VARCHAR(32) NOT NULL,
            requests_completed INTEGER DEFAULT 0 NOT NULL,
            requests_reserved INTEGER DEFAULT 0 NOT NULL,
            neurons_consumed INTEGER DEFAULT 0 NOT NULL,
            neurons_reserved INTEGER DEFAULT 0 NOT NULL,
            tokens_input INTEGER DEFAULT 0 NOT NULL,
            tokens_output INTEGER DEFAULT 0 NOT NULL,
            CONSTRAINT uq_ai_quota_period UNIQUE (organization_id, period)
        );
    """))

    # Create indexes for fast lookups
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_ai_cache_lookup ON aiextractioncache (organization_id, project_id, document_sha256);"))
    conn.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_ai_quota_org_period ON aiquotaledger (organization_id, period);"))


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text("DROP TABLE IF EXISTS aiquotaledger CASCADE;"))
    conn.execute(sa.text("DROP TABLE IF EXISTS aiextractioncache CASCADE;"))
    conn.execute(sa.text("ALTER TABLE project DROP COLUMN IF EXISTS ai_processing_authorized;"))
