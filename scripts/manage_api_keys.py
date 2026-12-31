"""Manage Nidaan developer API keys from the backend container."""

import argparse
import asyncio

from uuid import UUID

from sqlalchemy import select

from app.auth import create_developer_key
from app.db.models import APIKey
from app.db.session import AsyncSessionLocal, engine


async def issue_key(email: str, limit: int) -> None:
    email = email.strip().lower()

    if "@" not in email or len(email) > 320:
        raise ValueError("Provide a valid email address.")

    if limit < 1 or limit > 1_000_000:
        raise ValueError("Invalid daily limit.")

    record, raw_key = await create_developer_key(limit, email)

    print()
    print("Developer API key created")
    print(f"ID          : {record.id}")
    print(f"Developer   : {email}")
    print(f"Daily limit : {limit}")
    print()
    print("Copy this key now. It cannot be recovered.")
    print(raw_key)
    print()


async def list_keys() -> None:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(APIKey)
            .order_by(APIKey.created_at.desc())
        )

        records = result.scalars().all()

        if not records:
            print("No developer keys found.")
            return

        for record in records:
            print("-" * 65)
            print(f"ID          : {record.id}")
            print(f"Developer   : {record.user_email}")
            print(f"Prefix      : {record.key_prefix}...")
            print(f"Active      : {record.is_active}")
            print(f"Usage date  : {record.usage_date}")
            print(
                f"Usage       : "
                f"{record.requests_today}/{record.daily_limit}"
            )
            print(f"Last used   : {record.last_used_at}")


async def revoke_key(key_id: UUID) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            record = await session.get(
                APIKey,
                key_id,
                with_for_update=True,
            )

            if record is None:
                raise ValueError("API key ID not found.")

            record.is_active = False

    print(f"Revoked API key {key_id}")


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Manage Nidaan developer keys"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    issue = commands.add_parser("issue")
    issue.add_argument("--email", required=True)
    issue.add_argument("--limit", type=int, default=50)

    commands.add_parser("list")

    revoke = commands.add_parser("revoke")
    revoke.add_argument("--id", type=UUID, required=True)

    args = parser.parse_args()

    try:
        if args.command == "issue":
            await issue_key(args.email, args.limit)

        elif args.command == "list":
            await list_keys()

        elif args.command == "revoke":
            await revoke_key(args.id)

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
