"""SQLAlchemy setup.

- `Base` is the parent class for ORM models (see app/models).
- `create_db_engine()` builds an engine for one app instance. Each FastAPI app owns its own
  engine (stored on app.state), so tests can point an app at a temporary database.
- `init_db()` creates any missing tables at startup. There is no migration tool (such as Alembic)
  yet; that is a documented limitation acceptable for an MVP with one table.

All database access goes through the ORM, so values are always sent as bound parameters
(no string-built SQL and no SQL injection).
"""

from pathlib import Path

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def create_db_engine(url: str) -> Engine:
    kwargs: dict = {}
    if url.startswith("sqlite"):
        # FastAPI runs sync endpoints in a thread pool; let SQLite connections cross threads.
        kwargs["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            # An in-memory database lives inside one connection, so share that one connection.
            kwargs["poolclass"] = StaticPool
    return create_engine(url, **kwargs)


def create_session_factory(engine: Engine) -> sessionmaker:
    # expire_on_commit=False lets us read a ticket's fields after commit without another query.
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db(engine: Engine) -> None:
    """Create the SQLite file's folder (if needed) and any missing tables."""
    if engine.url.get_backend_name() == "sqlite" and engine.url.database not in (None, "", ":memory:"):
        Path(engine.url.database).parent.mkdir(parents=True, exist_ok=True)

    from app import models  # noqa: F401  (registers the model classes with Base.metadata)

    Base.metadata.create_all(engine)


def database_is_reachable(engine: Engine) -> bool:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
