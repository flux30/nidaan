import asyncio
import sys

from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


ROOT = Path(__file__).resolve().parents[1]


async def main():

    server = StdioServerParameters(
        command=sys.executable,
        args=[
            str(ROOT / "mcp_server.py"),
        ],
    )

    async with stdio_client(server) as (reader, writer):

        async with ClientSession(
            reader,
            writer,
        ) as session:

            await session.initialize()

            print("MCP connection established.\n")

            response = await session.list_tools()

            names = {
                tool.name
                for tool in response.tools
            }

            print("Available tools:")

            for name in sorted(names):
                print(f"  - {name}")

            required = {
                "check_backend_health",
                "list_incidents",
                "get_incident_report",
                "trigger_incident_triage",
            }

            if not required.issubset(names):
                raise RuntimeError(
                    "Required MCP tools are missing."
                )

            health = await session.call_tool(
                "check_backend_health",
                {},
            )

            if health.isError:
                raise RuntimeError(
                    "MCP backend health check failed."
                )

            print("\nBackend health:")

            for block in health.content:
                if hasattr(block, "text"):
                    print(block.text)

            incidents = await session.call_tool(
                "list_incidents",
                {"limit": 2},
            )

            if incidents.isError:
                raise RuntimeError(
                    "Unable to retrieve incidents."
                )

            print("\nRecent incidents:")

            for block in incidents.content:
                if hasattr(block, "text"):
                    print(block.text)

            print("\nMCP smoke test passed.")


if __name__ == "__main__":
    asyncio.run(main())