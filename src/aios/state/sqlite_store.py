"""
Generic SQLite/SQLAlchemy infrastructure.

Domains import `Base` and extend it with their own ORM models.
Domains call `make_engine(url)` or `get_default_engine()` to get a bound engine.

aios-core owns ZERO domain models — they live entirely in the domain repos.
"""

import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """
    Shared declarative base.

    Domain repos subclass this to register their models:

        from aios.state.sqlite_store import Base

        class MyModel(Base):
            __tablename__ = "my_table"
            ...
    """


def make_engine(database_url: str, echo: bool = False) -> Engine:
    """Create a SQLAlchemy engine from a URL string."""
    return create_engine(database_url, echo=echo)


def make_session_factory(engine: Engine) -> sessionmaker:
    """Return a sessionmaker bound to the given engine."""
    return sessionmaker(bind=engine)


def get_default_engine(
    env_var: str = "DATABASE_URL",
    default_path: str = "data/aios.db",
    echo: bool = False,
) -> Engine:
    """
    Build engine from environment variable or fallback to a local SQLite file.

    Args:
        env_var: Environment variable that may contain the database URL.
        default_path: Relative path to use if env_var is not set.
        echo: Whether to echo SQL statements.
    """
    url = os.getenv(env_var) or f"sqlite:///{Path(default_path).resolve()}"
    return make_engine(url, echo=echo)


def create_all_tables(engine: Engine) -> None:
    """Create all tables registered on Base (idempotent)."""
    Base.metadata.create_all(engine)


def get_session(engine: Engine) -> Session:
    """Open a new session. Caller is responsible for commit/close."""
    factory = make_session_factory(engine)
    return factory()
