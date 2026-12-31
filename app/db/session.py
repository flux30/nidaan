"""Async engine, request-scoped sessions and first-deployment schema bootstrap."""

import asyncio
from collections.abc import AsyncIterator

from sqlalchemy import inspect, make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.models import Base
from app.logger import configure_logging, get_logger

settings = get_settings()
logger = get_logger(__name__)

# Create one engine per process; connections are established lazily.
database_url = make_url(str(settings.database_url))
sslmode = database_url.query.get("sslmode")
connect_args = {}
if isinstance(sslmode, str):
    database_url = database_url.difference_update_query(["sslmode"])
    connect_args["ssl"] = sslmode

engine = create_async_engine(
    database_url,
    connect_args=connect_args,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout,
    pool_recycle=settings.db_pool_recycle,
    pool_pre_ping=True,
    echo=False,
    hide_parameters=True,  # Never include raw incident data in SQL exception parameters.
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,  # Avoid implicit IO when reading committed ORM objects.
    autoflush=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency; the caller explicitly controls commits."""
    async with AsyncSessionLocal() as session:
        # Context manager closes the session and rolls back uncommitted work,
        # including when a request raises or is cancelled.
        yield session


async def init_db() -> None:
    """Bootstrap an empty schema; not a replacement for schema migrations."""
    async with engine.begin() as connection:
        # Serialize bootstrap across API/worker processes in the same database.
        await connection.execute(text("SELECT pg_advisory_xact_lock(72612031)"))

        # pgvector must be installed before any VECTOR column/index is created.
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))

        # Importing Base from models registers all three mapped tables.
        await connection.run_sync(Base.metadata.create_all)

        # Verify that the expected tables actually exist after bootstrap.
        tables = await connection.run_sync(
            lambda sync_conn: set(inspect(sync_conn).get_table_names())
        )
        missing = set(Base.metadata.tables) - tables
        if missing:
            raise RuntimeError(f"Missing expected database tables: {sorted(missing)}")

    # Log only after the DDL transaction successfully commits.
    logger.info("database_initialized", tables=sorted(Base.metadata.tables))


async def close_db() -> None:
    # Call during API lifespan shutdown and worker shutdown.
    await engine.dispose()


async def _main() -> None:
    configure_logging()
    try:
        await init_db()
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(_main())
