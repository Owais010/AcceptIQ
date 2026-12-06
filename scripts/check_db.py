import sys
sys.path.insert(0, 'backend')
from app.core.db import engine
from sqlmodel import Session, text

with Session(engine) as session:
    users = session.exec(text('SELECT id, email FROM "user" WHERE email LIKE \'%demo@acceptiq.internal\'')).all()
    user_map = {str(u[0]): u[1] for u in users}
    memberships = session.exec(text('SELECT user_id, organization_id, role FROM membership')).all()
    print("Demo user memberships:")
    for m in memberships:
        if str(m[0]) in user_map:
            print(f"  {user_map.get(str(m[0]))} -> org:{m[1]} role:{m[2]}")
    proj_roles = session.exec(text('SELECT user_id, project_id, role FROM projectrole')).all()
    print("\nDemo user project roles:")
    for pr in proj_roles:
        if str(pr[0]) in user_map:
            print(f"  {user_map.get(str(pr[0]))} -> proj:{pr[1]} role:{pr[2]}")
