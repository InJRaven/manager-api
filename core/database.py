import sqlite3
from collections.abc import Generator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from core.config import settings
from core.models import Base

_url = settings.database_url
engine = create_engine(
    _url,
    connect_args={"check_same_thread": False, "timeout": 30} if _url.startswith("sqlite") else {},
    pool_pre_ping=True,
    echo=False,
)

# Enable WAL mode and busy timeout on every SQLite connection
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    Base.metadata.create_all(bind=engine)
    _add_missing_columns()


def _add_missing_columns():
    """create_all() never alters existing tables; add columns introduced later."""
    cols = {c["name"] for c in inspect(engine).get_columns("users")}
    if "shop_id" not in cols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE users ADD COLUMN shop_id INTEGER REFERENCES shops(id)"))
    cols = {c["name"] for c in inspect(engine).get_columns("sessions")}
    if "persistent" not in cols:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE sessions ADD COLUMN persistent BOOLEAN NOT NULL DEFAULT FALSE"))
