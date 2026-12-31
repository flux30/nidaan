import os

from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import httpx

from dotenv import dotenv_values
from mcp.server.fastmcp import FastMCP


ROOT = Path(__file__).resolve().parent

# Only read project .env during local source development.
LOCAL_ENV = {}

if (ROOT / "app" / "main.py").exists():

    LOCAL_ENV = dotenv_values(
        ROOT / ".env",
        interpolate=False,
    )


API_URL = "http://127.0.0.1:8000"

API_KEY = (
    os.getenv("NIDAAN_API_KEY")
    or LOCAL_ENV.get("API_KEY")
    or ""
).strip()


mcp = FastMCP("Nidaan")


# ---------------------------------------------------------
# Shared request handler
# ---------------------------------------------------------

async def backend_request(
    method: str,
    path: str,
    payload: dict | None = None,
    timeout: float = 20.0,
    authenticated: bool = True,
) -> dict | list:

    headers = {}

    if authenticated:

        if not API_KEY:

            raise RuntimeError(
                "Configure NIDAAN_API_KEY."
            )

        headers["X-API-Key"] = API_KEY

    try:

        async with httpx.AsyncClient(
            base_url=API_URL,
            headers=headers,
            timeout=timeout,
            trust_env=False,
        ) as client:

            response = await client.request(
                method,
                path,
                json=payload,
            )

            response.raise_for_status()

            return response.json()

    except httpx.HTTPStatusError as exc:

        raise RuntimeError(
            f"Nidaan returned HTTP "
            f"{exc.response.status_code}."
        ) from None

    except httpx.TimeoutException:

        raise RuntimeError(
            "Nidaan request timed out."
        ) from None

    except httpx.RequestError:

        raise RuntimeError(
            "Cannot connect to Nidaan at localhost:8000."
        ) from None


# ---------------------------------------------------------
# Tool 1: Backend health
# ---------------------------------------------------------

@mcp.tool()
async def check_backend_health() -> dict:

    """Check Nidaan, PostgreSQL and Redis health."""

    return await backend_request(
        "GET",
        "/health",
        authenticated=False,
    )


# ---------------------------------------------------------
# Tool 2: Recent incidents
# ---------------------------------------------------------

@mcp.tool()
async def list_incidents(
    limit: int = 10,
) -> list[dict]:

    """List recent microservice incidents."""

    if not 1 <= limit <= 100:
        raise ValueError(
            "Limit must be between 1 and 100."
        )

    return await backend_request(
        "GET",
        f"/incidents?limit={limit}",
    )


# ---------------------------------------------------------
# Tool 3: Retrieve RCA report
# ---------------------------------------------------------

@mcp.tool()
async def get_incident_report(
    incident_id: str,
) -> dict:

    """Retrieve an existing incident report and proposed patch."""

    validated = str(UUID(incident_id))

    return await backend_request(
        "GET",
        f"/incidents/{validated}",
    )


# ---------------------------------------------------------
# Tool 4: Background incident triage
# ---------------------------------------------------------

@mcp.tool()
async def trigger_incident_triage(
    service_name: str,
    logs: str,
    stack_trace: str = "",
    timestamp: str = "",
) -> dict:

    """
    Submit authorized, sanitized incident evidence for
    asynchronous investigation. Returns an incident ID.
    """

    parsed = (
        datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        )
        if timestamp
        else datetime.now(timezone.utc)
    )

    if parsed.utcoffset() is None:

        raise ValueError(
            "Timestamp must contain a timezone."
        )

    return await backend_request(
        "POST",
        "/webhook/incident",
        {
            "service_name": service_name,
            "logs": logs,
            "stack_trace": stack_trace or None,
            "timestamp": parsed.isoformat(),
        },
    )


# ---------------------------------------------------------
# Tool 5: Interactive debugging
# ---------------------------------------------------------

@mcp.tool()
async def analyze_code_error(
    error_log: str,
    file_path: str,
    code_snippet: str,
) -> dict:

    """
    Diagnose a live programming error using the supplied
    terminal error and authorized source code.

    Use a workspace-relative file path.

    Return the root cause, affected line, corrected snippet,
    explanation and proposed unified Git diff.

    Never send credentials or unrelated project files.
    Never apply the returned patch automatically.
    """

    if not error_log.strip():

        raise ValueError(
            "An error log is required."
        )

    if not code_snippet.strip():

        raise ValueError(
            "A source code snippet is required."
        )

    if len(code_snippet) > 24000:

        raise ValueError(
            "Select a smaller code snippet."
        )

    return await backend_request(
        "POST",
        "/debug/snippet",
        {
            "error_log": error_log,
            "file_path": file_path,
            "code_snippet": code_snippet,
        },
        timeout=65.0,
    )


def main():

    # stdout is reserved for MCP communication.
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()