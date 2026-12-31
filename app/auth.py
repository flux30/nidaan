"""Authentication and usage limits for Nidaan."""

import hashlib
import secrets

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy import select

from app.config import get_settings
from app.db.models import APIKey, Incident
from app.db.session import AsyncSessionLocal

api_key_header = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
)


@dataclass(frozen=True, slots=True)
class Principal:
    """Identity attached to an authenticated request."""

    key_id: UUID | None
    is_admin: bool
    user_email: str | None = None


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(
        raw_key.encode("utf-8")
    ).hexdigest()


async def create_developer_key(
    daily_limit: int, user_email: str | None = None
) -> tuple[APIKey, str]:
    """Persist a developer credential and return its raw value once."""
    raw_key = "ndn_live_" + secrets.token_urlsafe(32)
    digest = hash_api_key(raw_key)
    record = APIKey(
        user_email=user_email or f"auto-{digest[:12]}",
        key_hash=digest,
        key_prefix=raw_key[:17],
        daily_limit=daily_limit,
        is_active=True,
    )
    async with AsyncSessionLocal() as session:
        session.add(record)
        await session.flush()
        await session.commit()
    return record, raw_key


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or revoked API key.",
    )


async def verify_api_key(
    raw_key: str | None = Security(api_key_header),
) -> Principal:
    """Accept the admin credential or an active developer key."""

    if not raw_key or len(raw_key) > 256:
        raise unauthorized()

    admin_key = get_settings().api_key.get_secret_value()

    # Preserve existing local admin authentication.
    if secrets.compare_digest(
        raw_key.encode("utf-8"),
        admin_key.encode("utf-8"),
    ):
        return Principal(
            key_id=None,
            is_admin=True,
        )

    if not raw_key.startswith("ndn_live_"):
        raise unauthorized()

    digest = hash_api_key(raw_key)

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(APIKey).where(
                APIKey.key_hash == digest,
                APIKey.is_active.is_(True),
            )
        )

        record = result.scalar_one_or_none()

        if record is None:
            raise unauthorized()

        return Principal(
            key_id=record.id,
            is_admin=False,
            user_email=record.user_email,
        )


async def verify_admin_key(
    principal: Principal = Depends(verify_api_key),
) -> Principal:
    """Protect private GitHub and administrative operations."""

    if not principal.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Administrator access required.",
        )

    return principal


async def consume_analysis_quota(
    principal: Principal = Depends(verify_api_key),
) -> Principal:
    """Charge exactly one analysis request against today's quota."""

    if principal.is_admin:
        return principal

    now = datetime.now(timezone.utc)
    today = now.date()

    async with AsyncSessionLocal() as session:
        async with session.begin():
            # Lock the row to prevent concurrent quota bypass.
            result = await session.execute(
                select(APIKey)
                .where(APIKey.id == principal.key_id)
                .with_for_update()
            )

            record = result.scalar_one_or_none()

            if record is None or not record.is_active:
                raise unauthorized()

            if record.usage_date != today:
                record.usage_date = today
                record.requests_today = 0

            if record.requests_today >= record.daily_limit:
                raise HTTPException(
                    status_code=429,
                    detail=(
                        "Daily analysis limit reached. "
                        "Quota resets at 00:00 UTC."
                    ),
                )

            record.requests_today += 1
            record.last_used_at = now

    return principal


def scope_incidents(statement, principal: Principal):
    """Restrict developers to incidents created under their key."""

    if principal.is_admin:
        return statement

    return statement.where(
        Incident.api_key_id == principal.key_id
    )
