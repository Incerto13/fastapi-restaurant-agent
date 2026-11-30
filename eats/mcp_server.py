"""The MCP server: three read-only tools over the inspection data."""

from typing import Literal, get_args

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from eats.inspections import Borough, History, InspectionData, SearchResult

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


BOROUGHS = {b.lower(): b for b in get_args(Borough)}
Pest = Literal["rats", "mice", "roaches", "flies"]


def borough_name(borough: str | None) -> Borough | None:
    """"BROOKLYN" or "brooklyn" -> "Brooklyn". Models don't always match
    the case, and a strict enum made them retry."""
    if borough is None or not borough.strip():
        return None
    try:
        return BOROUGHS[" ".join(borough.split()).lower()]
    except KeyError:
        raise ValueError(f"borough must be one of {', '.join(BOROUGHS.values())}") from None


def build_server(data: InspectionData) -> MCPServer:
    mcp = MCPServer("nyc-restaurant-inspections")

    @mcp.tool(annotations=READ_ONLY)
    async def search_restaurants(
        name: str | None = None,
        borough: str | None = None,  # any case: "BROOKLYN" works
        building: str | int | None = None,  # models often send 43, not "43"
        street: str | None = None,
    ) -> list[SearchResult]:
        """Find NYC restaurants by name, by address, or both. Returns up to 10,
        best match first, each with its camis ID, address, latest letter grade
        and `match`. borough is one of Manhattan, Brooklyn, Queens, Bronx or
        Staten Island.

        Names match ignoring case, spaces and punctuation ("IX" finds "I X
        CAFE"). `match` says how: "exact" or "word" means the name is the one
        asked about; "partial" means the letters only appear inside a longer
        word ("IX" in "BAR SIX"), so it's probably NOT the place; "address"
        means it was found by building and street, whatever it's called.

        If the person gives an address, pass the building number as building
        and the street as street ("Lincoln Rd", "E Houston St" are fine), with
        the name if they gave one: when the name doesn't match there, the
        address alone decides. Common names have dozens of locations, so pass
        the street and borough whenever you know them."""
        try:
            return await data.search(name, borough_name(borough), None if building is None else str(building), street)
        except ValueError as err:
            raise ToolError(str(err)) from err

    @mcp.tool(annotations=READ_ONLY)
    async def recommend_restaurants(
        cuisine: str,
        zipcodes: list[str],
        grade: Literal["A", "B", "C"] | None = None,
        avoid: list[Pest] = [],
    ) -> list[History]:
        """The best restaurants of one cuisine in a set of NYC ZIP codes, up to
        5, judged by this app's fixed rules from the last 3 years of
        inspections: best verdict first, never a "skip". cuisine must be one
        of the city's categories, such as Thai, Japanese, Pizza, Mexican,
        Italian, Chinese, Korean, Indian, Coffee/Tea or Bakery
        Products/Desserts. Turn a neighborhood into its ZIP codes first: East
        Village is 10003 and 10009. grade keeps only restaurants whose current
        letter grade is that one ("with an A" is "A"). avoid leaves out any
        restaurant cited for those pests in the last 3 years ("no mice" is
        ["mice"])."""
        return await data.recommend(cuisine, zipcodes, grade, avoid)

    @mcp.tool(annotations=READ_ONLY)
    async def inspection_history(camis: str) -> History:
        """The last 3 years of Health Department inspections for one restaurant,
        by camis ID: each visit's date, score, grade and violations, plus how
        many visits cited rats, mice, roaches or flies, and how many times the
        restaurant was closed. Lower scores are better: 0-13 is an A, 14-27 a
        B, 28+ a C. grade/grade_date are the current letter grade and when it
        was issued; latest is the newest scored inspection. If grade_pending
        is true, the latest inspection scored 14+ and issued no grade yet (a
        re-inspection decides it), so the letter grade is out of date.
        verdict ("eat", "think twice" or "skip") and reasons are decided by
        this app's fixed rules from these records; facts restates the
        records in plain sentences."""
        history = await data.history(camis)
        if history is None:
            raise ToolError(f"no inspections in the last 3 years for camis {camis}")
        return history

    return mcp