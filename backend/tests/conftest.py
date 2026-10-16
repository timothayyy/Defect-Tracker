from dotenv import load_dotenv
load_dotenv()

import os
import pytest
from uuid import uuid4
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm import Session
from app.db.base import Base
from app.db.models import Role, RoleScope, Scope, UserRole
from app.db.session import get_db
from app.main import app
from fastapi.testclient import TestClient

TEST_DATABASE_URL = os.environ["TEST_DATABASE_URL"]

test_engine = create_engine(
    TEST_DATABASE_URL,
    pool_pre_ping=True
)

TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

@pytest.fixture(scope="session")
def setup_schema():
    Base.metadata.create_all(bind=test_engine)
    yield

@pytest.fixture()
def setup_session(setup_schema):
    connection = test_engine.connect()
    trans = connection.begin()
    session = Session(
            bind=connection, join_transaction_mode="create_savepoint"
        ) 
    yield session
    session.close()
    trans.rollback()
    connection.close()

@pytest.fixture()
def client(setup_session):
    def override_get_db():
        yield setup_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()

@pytest.fixture()
def grant_scopes(setup_session):
    """Give a user the named scopes through a role of its own."""
    def _grant(user, *scope_names):
        role = Role(name=f"test_role_{uuid4().hex[:8]}")
        setup_session.add(role)
        setup_session.flush()
        for name in scope_names:
            # The test database is not seeded, so create scopes on demand.
            scope = setup_session.query(Scope).filter(Scope.name == name).first()
            if scope is None:
                scope = Scope(name=name)
                setup_session.add(scope)
                setup_session.flush()
            setup_session.add(RoleScope(role_id=role.id, scope_id=scope.id))
        setup_session.add(UserRole(user_id=user.id, role_id=role.id))
        setup_session.commit()
    return _grant
    




