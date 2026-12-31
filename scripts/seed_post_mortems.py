import asyncio

from uuid import uuid5, NAMESPACE_URL

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.agent.tools import (
    embedding_configured,
    generate_embedding,
)

from app.config import get_settings

from app.db.models import PostMortem

from app.db.session import (
    AsyncSessionLocal,
    init_db,
    close_db,
)

from app.logger import configure_logging


settings = get_settings()


# Synthetic historical incidents for local development.
POST_MORTEMS = [

    {
        "slug": "db-pool-exhaustion",
        "title": "PostgreSQL connection pool exhaustion",
        "service_name": "payment-service",
        "content": """
Incident:
Payment requests started failing during peak traffic.

Symptoms:
SQLAlchemy QueuePool limit of size 5 overflow 10
reached. Connection timed out after 30 seconds.
HTTP 500 responses increased significantly.

Root cause:
A database session was created manually inside
process_payment() and was never closed when an
external payment gateway raised an exception.

This exhausted all available database connections.

Resolution:
Replaced manually managed sessions with async
context managers. Added explicit transaction
boundaries and ensured exceptions triggered rollback.

Prevention:
Monitor checked-out connections, connection wait
time and long-running database transactions.
Increasing pool size alone would only delay recurrence.
""".strip(),
    },

    {
        "slug": "redis-timeout",
        "title": "Redis timeout during cache retrieval",
        "service_name": "catalog-service",
        "content": """
Incident:
Product catalogue requests experienced intermittent
timeouts and increased response latency.

Symptoms:
redis.exceptions.TimeoutError: Timeout reading from socket.
Redis CPU reached saturation during cache refreshes.
Request latency exceeded five seconds.

Root cause:
A cache invalidation task scanned the entire Redis
keyspace using a blocking KEYS command during
production traffic.

Resolution:
Replaced blocking key searches with incremental SCAN
operations and performed cache invalidation in batches.

Prevention:
Configure bounded connection and socket timeouts,
monitor Redis command latency and implement a
controlled database fallback for cache failures.
""".strip(),
    },

    {
        "slug": "renamed-json-key",
        "title": "KeyError after upstream JSON field rename",
        "service_name": "order-service",
        "content": """
Incident:
Order creation failed following a customer-service
API deployment.

Symptoms:
KeyError: 'customer_id'
The order-service expected payload["customer_id"].
The incoming JSON contained customerId instead.

Root cause:
The upstream customer-service changed its JSON
contract from snake_case to camelCase without
maintaining backward compatibility.

Resolution:
Updated the consumer to accept both customer_id
and customerId during the migration period.
Added schema validation for missing identifiers.

Prevention:
Introduce API versioning, consumer-driven contract
tests and backward-compatible field migrations.
Avoid silently accepting missing customer identifiers.
""".strip(),
    },

    {
        "slug": "expired-api-secret",
        "title": "Expired API credential caused authentication failure",
        "service_name": "notification-service",
        "content": """
Incident:
The notification service stopped delivering emails
and transactional messages.

Symptoms:
HTTP 401 Unauthorized responses from the email provider.
AuthenticationError: API credential expired.
Repeated retries produced identical failures.

Root cause:
The external provider's API secret expired while
the service continued using the previous credential.

Resolution:
Rotated the expired credential through the secret
manager and restarted affected workloads to load
the updated value.

Prevention:
Configure expiration alerts, automated rotation and
authentication monitoring. Avoid retrying permanent
authentication failures indefinitely.
""".strip(),
    },

    {
        "slug": "worker-oom-kill",
        "title": "Container OOMKilled during report generation",
        "service_name": "report-service",
        "content": """
Incident:
The report generation worker restarted repeatedly
while processing large monthly exports.

Symptoms:
Container exit code 137.
Kubernetes termination reason OOMKilled.
Memory consumption exceeded the container limit.

Root cause:
The worker loaded an entire multi-million-row
database result into memory before constructing
a CSV export.

Resolution:
Replaced full result materialization with streaming
database queries and incremental CSV generation.
Reduced concurrent export jobs.

Prevention:
Monitor resident memory, implement bounded batch
sizes and configure realistic memory limits based
on load-testing measurements.
""".strip(),
    },
]


async def seed_post_mortems() -> None:

    if not embedding_configured():
        raise SystemExit(
            "Embedding credentials are missing. "
            "Configure GEMINI_API_KEY before seeding."
        )

    await init_db()

    print("\nStarting historical knowledge base seeding...")
    print(f"Provider: {settings.embedding_provider}")
    print(f"Model: {settings.embedding_model}")
    print(f"Dimensions: {settings.embedding_dimensions}\n")

    records = []

    for index, item in enumerate(POST_MORTEMS, start=1):

        print(
            f"[{index}/{len(POST_MORTEMS)}] "
            f"Embedding: {item['title']}"
        )

        # Stable IDs prevent duplicates when the script is rerun.
        document_id = uuid5(
            NAMESPACE_URL,
            f"rca-agent/demo/{item['slug']}",
        )

        embedding = await generate_embedding(
            text=(
                f"Service: {item['service_name']}\n"
                f"{item['content']}"
            ),
            is_document=True,
            title=item["title"],
        )

        records.append(
            {
                "id": document_id,
                "title": item["title"],
                "service_name": item["service_name"],
                "content": item["content"],
                "embedding": embedding,
            }
        )

        # Space out requests on free-tier accounts.
        if index < len(POST_MORTEMS):
            await asyncio.sleep(1)

    # Store all five documents in a single transaction.
    async with AsyncSessionLocal() as session:

        async with session.begin():

            for record in records:

                statement = insert(PostMortem).values(
                    **record
                )

                statement = statement.on_conflict_do_update(
                    index_elements=[PostMortem.id],
                    set_={
                        "title": statement.excluded.title,
                        "service_name": (
                            statement.excluded.service_name
                        ),
                        "content": statement.excluded.content,
                        "embedding": statement.excluded.embedding,
                    },
                )

                await session.execute(statement)

        total = await session.scalar(
            select(func.count()).select_from(PostMortem)
        )

    print("\nSeeding completed successfully.")
    print(f"Documents inserted or updated: {len(records)}")
    print(f"Total documents in PostgreSQL: {total}")


async def main() -> None:

    configure_logging()

    try:
        await seed_post_mortems()

    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())