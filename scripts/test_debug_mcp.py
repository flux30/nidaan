import asyncio
import json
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

    async with stdio_client(server) as streams:

        async with ClientSession(
            *streams
        ) as session:

            await session.initialize()

            tools = await session.list_tools()

            print("\nAvailable Nidaan tools:\n")

            names = set()

            for tool in tools.tools:

                names.add(tool.name)

                print(f"- {tool.name}")

            if "analyze_code_error" not in names:

                raise RuntimeError(
                    "Debugging tool is unavailable."
                )

            code = (
                "def create_order(payload):\n"
                '    customer_id = payload["customer_id"]\n'
                '    return {"customer_id": customer_id}\n'
            )

            result = await session.call_tool(
                "analyze_code_error",
                {
                    "error_log": (
                        "KeyError: 'customer_id'. "
                        "The input payload contains "
                        '{"customerId": 4821}.'
                    ),
                    "file_path": "[E2E_TEST]/app/services/orders.py",
                    "code_snippet": code,
                },
            )

            if result.isError:

                for item in result.content:

                    if hasattr(item, "text"):
                        print(item.text)

                raise RuntimeError(
                    "Nidaan debugging request failed."
                )

            data = result.structuredContent

            if not data:

                data = json.loads(
                    result.content[0].text
                )

            if "result" in data and "root_cause" not in data:
                data = data["result"]

            print("\nROOT CAUSE")
            print("-" * 60)
            print(data["root_cause"])

            print("\nCONFIDENCE")
            print("-" * 60)
            print(f"{data['confidence_score']:.1%}")

            print("\nEXPLANATION")
            print("-" * 60)
            print(data["explanation"])

            print("\nPROPOSED GIT DIFF")
            print("-" * 60)
            print(data.get("patch") or "No patch generated.")

            assert data["original_code"] == code

            assert 0 <= data["confidence_score"] <= 1

            assert data.get("patch")

            assert "@@ -" in data["patch"]

            print("\nNidaan MCP debugging test passed.")


if __name__ == "__main__":
    asyncio.run(main())
