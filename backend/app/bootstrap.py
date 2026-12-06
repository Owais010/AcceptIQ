"""Idempotent development workspace seed. Never enable demo bootstrap in production."""
from sqlmodel import Session, select
from app.core.config import settings
from app.core.db import engine, init_db
from app.models import User
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole


def main():
    if settings.FASTAPI_ENV != "development":
        raise RuntimeError("Development bootstrap is disabled outside development")
    with Session(engine) as db:
        init_db(db)
        user = db.exec(select(User).where(User.email == settings.FIRST_SUPERUSER)).one()
        if db.exec(select(Membership).where(Membership.user_id == user.id)).first():
            return
        user.full_name = "Workspace administrator"
        org = Organization(name="AcceptIQ development")
        db.add(org)
        db.flush()
        db.add(Membership(organization_id=org.id, user_id=user.id, is_admin=True))
        project = Project(organization_id=org.id, name="ShopFlow staging", key="SHOP", description="Synthetic e-commerce UAT workspace. No real customers or payments.")
        db.add(project)
        db.flush()
        db.add(ProjectRole(project_id=project.id, user_id=user.id, role="pm"))
        db.add(user)
        db.commit()


if __name__ == "__main__":
    main()
