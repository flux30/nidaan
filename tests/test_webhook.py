from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

from app.config import get_settings
from app.db.session import get_session
from app.main import app


settings = get_settings()


@pytest_asyncio.fixture
async def client(monkeypatch):

    # Mock PostgreSQL session.
    session = MagicMock()

    session.execute = AsyncMock()
    session.commit = AsyncMock()

    def assign_incident_id():

        incident = session.add.call_args.args[0]

        incident.id = uuid4()

    session.flush = AsyncMock(
        side_effect=assign_incident_id
    )

    # Mock Redis and ARQ.
    redis = MagicMock()

    redis.ping = AsyncMock(return_value=True)

    redis.enqueue_job = AsyncMock(
        return_value=MagicMock()
    )

    async def override_session():
        yield session

    app.dependency_overrides[get_session] = (
        override_session
    )

    monkeypatch.setattr(
        app.state,
        "redis",
        redis,
        raising=False,
    )

    transport = httpx.ASGITransport(app=app)

    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as test_client:

            yield test_client, session, redis

    finally:
        app.dependency_overrides.pop(
            get_session,
            None,
        )


@pytest.fixture
def incident_payload():

    return {
        "service_name": "order-service",
        "timestamp": "2026-12-30T10:30:00Z",
        "logs": "ERROR KeyError: customer_id",
        "stack_trace": "KeyError: 'customer_id'",
    }


# ---------------------------------------------------------
# Test 1: Health endpoint
# ---------------------------------------------------------

@pytest.mark.asyncio
async def test_health(client):

    http_client, session, redis = client

    response = await http_client.get("/health")

    assert response.status_code == 200

    assert response.json() == {
        "status": "healthy",
        "database": "connected",
        "redis": "connected",
    }

    session.execute.assert_awaited_once()

    redis.ping.assert_awaited_once()


# ---------------------------------------------------------
# Test 2: Missing API key
# ---------------------------------------------------------

@pytest.mark.asyncio
async def test_missing_api_key(
    client,
    incident_payload,
):

    http_client, session, redis = client

    response = await http_client.post(
        "/webhook/incident",
        json=incident_payload,
    )

    assert response.status_code == 401

    session.add.assert_not_called()

    redis.enqueue_job.assert_not_awaited()


# ---------------------------------------------------------
# Test 3: Invalid API key
# ---------------------------------------------------------

@pytest.mark.asyncio
async def test_invalid_api_key(
    client,
    incident_payload,
):

    http_client, session, redis = client

    response = await http_client.post(
        "/webhook/incident",
        json=incident_payload,
        headers={
            "X-API-Key": "incorrect-api-key",
        },
    )

    assert response.status_code == 401

    session.add.assert_not_called()

    redis.enqueue_job.assert_not_awaited()


# ---------------------------------------------------------
# Test 4: Valid webhook
# ---------------------------------------------------------

@pytest.mark.asyncio
async def test_valid_incident(
    client,
    incident_payload,
):

    http_client, session, redis = client

    response = await http_client.post(
        "/webhook/incident",
        json=incident_payload,
        headers={
            "X-API-Key": settings.api_key.get_secret_value(),
        },
    )

    assert response.status_code == 202

    data = response.json()

    assert data["status"] == "queued"

    # Verify that the response contains a valid UUID.
    incident_id = str(UUID(data["incident_id"]))

    session.add.assert_called_once()

    session.flush.assert_awaited_once()

    session.commit.assert_awaited_once()

    redis.enqueue_job.assert_awaited_once_with(
        "run_rca_task",
        incident_id,
        _job_id=f"rca:{incident_id}",
    )


# ---------------------------------------------------------
# Test 5: Invalid request payload
# ---------------------------------------------------------

@pytest.mark.asyncio
async def test_invalid_payload(client):

    http_client, session, redis = client

    response = await http_client.post(
        "/webhook/incident",
        json={
            "service_name": "",
            "logs": "",
        },
        headers={
            "X-API-Key": settings.api_key.get_secret_value(),
        },
    )

    assert response.status_code == 422

    session.add.assert_not_called()

    redis.enqueue_job.assert_not_awaited()