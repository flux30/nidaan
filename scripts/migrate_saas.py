"""Add developer API keys and editor incident ownership."""

import asyncio

from sqlalchemy import text

from app.db.models import APIKey
from app.db.session import engine


async def migrate() -> None:
    async with engine.begin() as connection:
        # Create the new API key table.
        await connection.run_sync(
            lambda conn: APIKey.__table__.create(
                bind=conn,
                checkfirst=True,
            )
        )

        # Upgrade the existing incidents table.
        statements = [
            """
            ALTER TABLE incidents
            ADD COLUMN IF NOT EXISTS api_key_id UUID
            REFERENCES api_keys(id)
            ON DELETE RESTRICT
            """,
            """
            ALTER TABLE incidents
            ADD COLUMN IF NOT EXISTS source VARCHAR(32)
            NOT NULL DEFAULT 'webhook'
            """,
            """
            ALTER TABLE incidents
            ADD COLUMN IF NOT EXISTS finding_hash VARCHAR(64)
            """,
            """
            CREATE INDEX IF NOT EXISTS ix_incidents_api_key_id
            ON incidents(api_key_id)
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_incidents_finding_hash
            ON incidents(finding_hash)
            """,
            """
            CREATE INDEX IF NOT EXISTS ix_incidents_owner_created
            ON incidents(api_key_id, created_at DESC)
            """,
        ]

        for statement in statements:
            await connection.execute(text(statement))

    print("Nidaan SaaS migration completed successfully.")


async def main() -> None:
    try:
        await migrate()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
