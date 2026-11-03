from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from admin.main import app
from core.database import Base, get_db
from core.models import SessionModel, Shop, User
from core.rbac import seed_rbac
from core.security import generate_csrf_token, generate_session_token, hash_password

test_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

Base.metadata.create_all(bind=test_engine)


@pytest.fixture(autouse=True)
def clean_db():
    yield
    with test_engine.connect() as conn:
        conn.execute(text("PRAGMA foreign_keys = OFF"))
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
        conn.execute(text("PRAGMA foreign_keys = ON"))
        conn.commit()


@pytest.fixture
def db_session():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, base_url="http://testserver") as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def shops(db_session):
    seed_rbac(db_session)
    return {s.code: s for s in db_session.query(Shop).all()}


@pytest.fixture
def seed_users(db_session, shops):
    owner = User(
        username="owner",
        password_hash=hash_password("Password123!"),
        role="owner",
        is_active=True,
    )
    operator = User(
        username="operator",
        password_hash=hash_password("Password123!"),
        role="operator",
        shop_id=shops["TU"].id,
        is_active=True,
    )
    viewer = User(
        username="viewer",
        password_hash=hash_password("Password123!"),
        role="viewer",
        shop_id=shops["TU"].id,
        is_active=True,
    )
    db_session.add_all([owner, operator, viewer])
    db_session.commit()
    db_session.refresh(owner)
    db_session.refresh(operator)
    db_session.refresh(viewer)
    return {"owner": owner, "operator": operator, "viewer": viewer}


def create_user_session(db_session, user: User) -> tuple[str, str]:
    session_id = generate_session_token()
    csrf_token = generate_csrf_token()
    sess = SessionModel(
        id=session_id,
        user_id=user.id,
        expires_at=datetime.now(UTC) + timedelta(hours=12),
        ip="127.0.0.1",
    )
    db_session.add(sess)
    db_session.commit()
    return session_id, csrf_token
