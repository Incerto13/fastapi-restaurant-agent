"""Connect to the running server's /mcp like any MCP client would, list the
tools and call one: uv run python -m eats.mcpcheck"""

import asyncio
import sys

from mcp import Client


async def main(url: str) -> None:
    async with Client(url) as client:
        print(f"connected: {client.server_info.name}, protocol {client.protocol_version}")
        for tool in (await client.list_tools()).tools:
            print(f"tool: {tool.name}")
        result = await client.call_tool("search_restaurants", {"name": "katz", "borough": "Manhattan"})
        for r in result.structured_content["result"]:
            print(f"  {r['camis']}  {r['name']}, {r['address']}: grade {r['grade']}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8082/mcp"))