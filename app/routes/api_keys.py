"""Rate-limited provisioning for new extension installations."""

import asyncio
from ipaddress import IPv6Address, ip_address, ip_network

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from redis.exceptions import RedisError

from app.auth import create_developer_key, hash_api_key

router = APIRouter(prefix="/api-keys", tags=["API keys"])

DAILY_ANALYSIS_LIMIT = 50
ISSUANCE_LIMIT = 3
ISSUANCE_WINDOW_SECONDS = 24 * 60 * 60

# Check and reserve a slot atomically across API processes.
RESERVE_SLOT = """
local count = tonumber(redis.call('GET', KEYS[1]) or '0')
if count >= tonumber(ARGV[1]) then
    return redis.call('TTL', KEYS[1])
end
if count == 0 then
    redis.call('SET', KEYS[1], 1, 'EX', ARGV[2])
else
    redis.call('INCR', KEYS[1])
end
return -1
"""


class AutoKeyResponse(BaseModel):
    api_key: str
    label: str
    daily_limit: int


@router.post("/auto", status_code=201)
async def auto_key(request: Request, response: Response) -> AutoKeyResponse:
    """Issue a free developer key to a new installation."""
    if request.client is None:
        raise HTTPException(400, "Client address is unavailable.")
    try:
        address = ip_address(request.client.host)
    except ValueError:
        raise HTTPException(400, "Client address is unavailable.") from None

    if isinstance(address, IPv6Address):
        client = str(address.ipv4_mapped or ip_network((address, 64), strict=False))
    else:
        client = str(address)

    bucket = f"nidaan:api-key-issuance:{hash_api_key(client)}"
    try:
        async with asyncio.timeout(3):
            retry_after = await request.app.state.redis.eval(
                RESERVE_SLOT, 1, bucket, ISSUANCE_LIMIT, ISSUANCE_WINDOW_SECONDS
            )
    except (RedisError, TimeoutError):
        raise HTTPException(503, "Key provisioning is temporarily unavailable.") from None

    if retry_after >= 0:
        raise HTTPException(
            429,
            "Automatic key issuance limit reached.",
            headers={"Retry-After": str(max(1, retry_after))},
        )

    record, raw_key = await create_developer_key(DAILY_ANALYSIS_LIMIT)
    response.headers["Cache-Control"] = "no-store"
    return AutoKeyResponse(
        api_key=raw_key, label=record.user_email, daily_limit=record.daily_limit
    )
