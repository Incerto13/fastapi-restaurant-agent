"""The MCP server: three read-only tools over the inspection data."""

from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from eats.inspections import Borough, History, InspectionData, Restaurant

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


def build_server(data: InspectionData) -> MCPServer:
    mcp = MCPServer("nyc-restaurant-inspections")

    @mcp.tool(annotations=READ_ONLY)
    async def search_restaurants(
        name: str, borough: Borough | None = None, street: str | None = None
    ) -> list[Restaurant]:
        """Find NYC restaurants by name (part of the name is enough, case doesn't
        matter). Returns up to 10, each with its camis ID, address and latest
        letter grade. Common names have dozens of locations and only 10 come
        back, so if the person mentions a street, pass its name (e.g. "Carmine",
        "Houston") as street, and pass the borough when you know it."""
        return await data.search(name, borough, street)

    @mcp.tool(annotations=READ_ONLY)
    async def find_restaurants(
        cuisine: str, zipcodes: list[str], grade: Literal["A", "B", "C"] = "A"
    ) -> list[Restaurant]:
        """Find restaurants of one cuisine in a set of NYC ZIP codes whose latest
        letter grade is `grade`. cuisine must be one of the city's categories,
        such as Thai, Japanese, Pizza, Mexican, Italian, Chinese, Korean, Indian,
        Coffee/Tea or Bakery Products/Desserts. Turn a neighborhood into its ZIP
        codes first: East Village is 10003 and 10009."""
        return await data.find(cuisine, zipcodes, grade)

    @mcp.tool(annotations=READ_ONLY)
    async def inspection_history(camis: str) -> History:
        """The last 3 years of Health Department inspections for one restaurant,
        by camis ID: each visit's date, score, grade and violations, plus how
        many visits cited rats, mice, roaches or flies, and how many times the
        restaurant was closed. Lower scores are better: 0-13 is an A."""
        history = await data.history(camis)
        if history is None:
            raise ToolError(f"no inspections in the last 3 years for camis {camis}")
        return history

    return mcp