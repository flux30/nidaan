import asyncio
import time

from datetime import datetime, timezone

import httpx

from app.config import get_settings


settings = get_settings()

BASE_URL = "http://localhost:8000"

POLL_INTERVAL = 3
POLL_TIMEOUT = 360


def utc_timestamp() -> str:

    return datetime.now(
        timezone.utc
    ).isoformat()


# ---------------------------------------------------------
# Scenario 1: Breaking JSON contract
# ---------------------------------------------------------

def key_error_scenario() -> dict:

    timestamp = utc_timestamp()

    return {
        "service_name": "order-service",
        "timestamp": timestamp,

        "logs": (
            f"{timestamp} INFO Received order creation request\n"
            f"{timestamp} INFO Fetching customer details\n"
            f"{timestamp} INFO customer-service returned HTTP 200\n"
            f'{timestamp} INFO Response: '
            '{"customerId": 4821, "name": "Demo Customer"}\n'
            f"{timestamp} WARNING Upstream customer-service "
            "was upgraded to API version 2\n"
            f"{timestamp} ERROR Failed to create order\n"
            f"{timestamp} ERROR KeyError: 'customer_id'\n"
            "Relevant source file: app/services/orders.py\n"
            "Source excerpt starting at line 40:\n"
            "async def create_order(payload):\n"
            "    # Extract customer information\n"
            '    customer_id = payload["customer_id"]\n'
            "    order = await save_order(customer_id)\n"
            "    return order\n"
        ),

        "stack_trace": (
            "Traceback (most recent call last):\n"
            '  File "app/routes/orders.py", line 27, '
            "in submit_order\n"
            "    return await create_order(payload)\n"
            '  File "app/services/orders.py", line 42, '
            "in create_order\n"
            '    customer_id = payload["customer_id"]\n'
            "KeyError: 'customer_id'"
        ),
    }


# ---------------------------------------------------------
# Scenario 2: Database connection pool exhaustion
# ---------------------------------------------------------

def database_scenario() -> dict:

    timestamp = utc_timestamp()

    return {
        "service_name": "payment-service",
        "timestamp": timestamp,

        "logs": (
            f"{timestamp} INFO Processing payment request\n"
            f"{timestamp} WARNING Active DB connections: 15/15\n"
            f"{timestamp} WARNING Database pool saturation: 100%\n"
            f"{timestamp} ERROR Payment gateway unavailable\n"
            f"{timestamp} ERROR Database connection timeout\n"
            f"{timestamp} ERROR QueuePool limit of size 5 "
            "overflow 10 reached, connection timed out, "
            "timeout 30.00\n"
            "Relevant source file: app/services/payments.py\n"
            "Source excerpt starting at line 55:\n"
            "async def process_payment(payment):\n"
            "    session = AsyncSessionLocal()\n"
            "    await session.execute(select(Account))\n"
            "    result = await call_payment_gateway(payment)\n"
            "    await session.commit()\n"
            "    await session.close()\n"
            "    return result\n"
        ),

        "stack_trace": (
            "Traceback (most recent call last):\n"
            '  File "app/services/payments.py", line 57, '
            "in process_payment\n"
            "    await session.execute(select(Account))\n"
            "sqlalchemy.exc.TimeoutError: "
            "QueuePool limit of size 5 overflow 10 reached, "
            "connection timed out, timeout 30.00"
        ),
    }


# ---------------------------------------------------------
# Display the final RCA report
# ---------------------------------------------------------

def display_report(incident: dict) -> None:

    report = incident.get("report")

    if not report:
        print("No RCA report was returned.")
        return

    print("\n" + "=" * 70)
    print("ROOT CAUSE ANALYSIS REPORT")
    print("=" * 70)

    print(f"Incident ID      : {incident['id']}")
    print(f"Service          : {incident['service_name']}")
    print(f"Status           : {incident['status']}")

    print(
        f"Confidence       : "
        f"{report['confidence_score']:.1%}"
    )

    print(
        f"Correction loops : "
        f"{report['iteration_count']}"
    )

    print(
        f"Affected file    : "
        f"{report.get('affected_file') or 'Unknown'}"
    )

    print(
        f"Affected line    : "
        f"{report.get('affected_line') or 'Unknown'}"
    )

    print("\nROOT CAUSE")
    print("-" * 70)
    print(report["root_cause_summary"])

    print("\nPRIMARY EVIDENCE")
    print("-" * 70)

    for index, evidence in enumerate(
        report["primary_evidence"],
        start=1,
    ):

        print(
            f"\n{index}. "
            f"{evidence.get('source', 'unknown').upper()}"
        )

        print(
            f"   Evidence ID: "
            f"{evidence.get('evidence_id')}"
        )

        print(
            f"   {evidence.get('explanation', '')}"
        )

    print("\nSUGGESTED FIX")
    print("-" * 70)

    print(
        report.get("fix_explanation")
        or "Insufficient evidence to suggest a fix."
    )

    print("\nPROPOSED GIT DIFF")
    print("-" * 70)

    print(
        report.get("patch")
        or "No patch generated."
    )

    print("\n" + "=" * 70)


# ---------------------------------------------------------
# Submit and monitor incident
# ---------------------------------------------------------

async def simulate_incident(
    client: httpx.AsyncClient,
    payload: dict,
) -> bool:

    print(
        f"\nSubmitting incident for "
        f"{payload['service_name']}..."
    )

    response = await client.post(
        "/webhook/incident",
        json=payload,
    )

    response.raise_for_status()

    incident_id = response.json()["incident_id"]

    print(f"Incident ID: {incident_id}")
    print("Waiting for the RCA worker...")

    deadline = time.monotonic() + POLL_TIMEOUT

    while time.monotonic() < deadline:

        response = await client.get(
            f"/incidents/{incident_id}"
        )

        response.raise_for_status()

        incident = response.json()

        current_status = incident["status"]

        print(f"Status: {current_status}")

        if current_status == "completed":

            display_report(incident)

            return True

        if current_status == "failed":

            print(
                "Analysis failed:",
                incident.get("failure_reason"),
            )

            print("Inspect the ARQ worker logs.")

            return False

        await asyncio.sleep(POLL_INTERVAL)

    print("Timed out waiting for the RCA report.")

    return False


async def main() -> None:

    headers = {
        "X-API-Key": settings.api_key.get_secret_value(),
    }

    async with httpx.AsyncClient(
        base_url=BASE_URL,
        headers=headers,
        timeout=15.0,
    ) as client:

        # Check backend readiness before submitting incidents.
        health = await client.get("/health")

        health.raise_for_status()

        print("Backend health:", health.json())

        scenarios = [
            key_error_scenario,
            database_scenario,
        ]

        successful = 0

        for index, scenario in enumerate(
            scenarios,
            start=1,
        ):

            print("\n" + "#" * 70)
            print(f"CRASH SCENARIO {index}")
            print("#" * 70)

            try:

                completed = await simulate_incident(
                    client,
                    scenario(),
                )

                successful += int(completed)

            except httpx.HTTPError as exc:

                print(f"HTTP request failed: {exc}")

            if index < len(scenarios):
                await asyncio.sleep(3)

        print("\nSIMULATION SUMMARY")
        print(f"Total incidents: {len(scenarios)}")
        print(f"Completed: {successful}")
        print(f"Failed: {len(scenarios) - successful}")

        if successful != len(scenarios):
            raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())