from pathlib import Path
from sqlalchemy.schema import CreateTable, CreateIndex
from app.models import SQLModel
from app.modules.organizations import models
from app.modules.requirements import models as req_models
from app.modules.releases import models as rel_models
from app.modules.evidence import models as evi_models
from app.modules.issues import models as issue_models
from app.modules.signoff import models as signoff_models
from sqlalchemy.dialects import postgresql

statements = [
    "CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY);"
]

for table in SQLModel.metadata.sorted_tables:
    stmt = str(CreateTable(table).compile(dialect=postgresql.dialect())).strip()
    statements.append(stmt + ";")
    for index in table.indexes:
        idx_stmt = str(CreateIndex(index).compile(dialect=postgresql.dialect())).strip()
        statements.append(idx_stmt + ";")

statements.append("INSERT INTO alembic_version (version_num) VALUES ('a1b2c3d4e5f6');")

full_sql = "\n\n".join(statements)
Path("clean_supabase_schema.sql").write_text(full_sql, encoding="utf-8")
print(f"Generated clean schema: {len(statements)} statements, {len(full_sql)} characters")
