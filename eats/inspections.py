"""NYC restaurant inspection results, read live from NYC Open Data.

Dataset 43nn-pn8j has one row per violation cited, so an inspection with
four violations is four rows. Every row repeats the restaurant's details.
"""

import datetime as dt
from typing import Literal

import httpx
from pydantic import BaseModel

DATASET_URL = "https://data.cityofnewyork.us/resource/43nn-pn8j.json"

Borough = Literal["Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island"]

# Violation codes for pests. The descriptions have changed wording over the
# years; the codes haven't.
PESTS = {"04K": "rats", "04L": "mice", "04M": "roaches", "04N": "flies"}

# New restaurants that haven't been inspected yet have this placeholder date.
NEVER_INSPECTED = "1900-01-01"


class Restaurant(BaseModel):
    camis: str  # the city's ID for one restaurant
    name: str
    address: str
    borough: str
    zipcode: str
    cuisine: str
    grade: str | None  # latest letter grade (A, B or C); None if never graded
    grade_date: str | None
    last_inspected: str | None  # None if never inspected


class Violation(BaseModel):
    code: str
    description: str
    critical: bool


class Inspection(BaseModel):
    date: str
    type: str
    score: int | None
    grade: str | None
    closed: bool  # the Health Department closed the restaurant that day
    violations: list[Violation]


class History(BaseModel):
    restaurant: Restaurant
    inspections: list[Inspection]  # newest first
    pests: dict[str, int]  # {"mice": 2} = mice cited at 2 inspections
    closures: int


def soql_string(value: str) -> str:
    """Quote a value for a SoQL query: wrap it in ' and double any ' inside."""
    return "'" + value.replace("'", "''") + "'"


def day(timestamp: str | None) -> str | None:
    """'2026-11-23T00:00:00.000' -> '2026-11-23'."""
    return timestamp[:10] if timestamp else None


def restaurants_from_rows(rows: list[dict]) -> list[Restaurant]:
    """One Restaurant per camis, in the order first seen. rows must be newest first."""
    found: dict[str, Restaurant] = {}
    for row in rows:
        camis = row["camis"]
        if camis not in found:
            inspected = day(row.get("inspection_date"))
            found[camis] = Restaurant(
                camis=camis,
                name=row.get("dba", "").strip(),
                address=" ".join(
                    f"{row.get('building', '')} {row.get('street', '')}".split()
                ),
                borough=row.get("boro", ""),
                zipcode=row.get("zipcode", ""),
                cuisine=row.get("cuisine_description", ""),
                grade=None,
                grade_date=None,
                last_inspected=None if inspected == NEVER_INSPECTED else inspected,
            )
        restaurant = found[camis]
        if restaurant.grade is None and row.get("grade") in ("A", "B", "C"):
            restaurant.grade = row["grade"]
            restaurant.grade_date = day(row.get("grade_date") or row.get("inspection_date"))
    return list(found.values())


def group_inspections(rows: list[dict]) -> list[Inspection]:
    """Turn violation rows (newest first) into one Inspection per visit."""
    visits: dict[tuple[str, str], Inspection] = {}
    for row in rows:
        date = day(row.get("inspection_date"))
        if date is None or date == NEVER_INSPECTED:
            continue
        key = (date, row.get("inspection_type", ""))

        # 1. The first row of a visit creates its Inspection
        if key not in visits:
            score = row.get("score")
            visits[key] = Inspection(
                date=date,
                type=key[1],
                score=int(score) if score else None,
                grade=row.get("grade"),
                closed=False,
                violations=[],
            )
        visit = visits[key]

        # 2. Any row of the visit can say the restaurant was closed.
        if "closed by dohmh" in row.get("action", "").lower():
            visit.closed = True

        # 3. A row with a violation code adds a Violation.
        if row.get("violation_code"):
            visit.violations.append(
                Violation(
                    code=row["violation_code"],
                    description=row.get("violation_description", ""),
                    critical=row.get("critical_flag") == "Critical",
                )
            )
    return list(visits.values())



def count_pests(inspections: list[Inspection]) -> dict[str, int]:
    """How many inspections cited each pest. A pest cited twice in one visit counts once."""
    counts: dict[str, int] = {}
    for inspection in inspections:
        # The pests in this one visit, each name once: a set drops the duplicate "mice".
        pests_this_visit = {PESTS[v.code] for v in inspection.violations if v.code in PESTS}
        for pest in pests_this_visit:
            counts[pest] = counts.get(pest, 0) + 1
    return counts


class InspectionData:
    """Queries the dataset. One instance shares one HTTP client."""

    def __init__(self, http: httpx.AsyncClient, app_token: str | None = None):
        self.http = http
        self.headers = {"X-App-Token": app_token} if app_token else {}

    async def rows(self, where: str, limit: int) -> list[dict]:
        params = {"$where": where, "$order": "inspection_date DESC", "$limit": limit}
        resp = await self.http.get(DATASET_URL, params=params, headers=self.headers)
        resp.raise_for_status()
        return resp.json()

    async def search(
        self, name: str, borough: Borough | None = None, street: str | None = None
    ) -> list[Restaurant]:
        where = f"upper(dba) like {soql_string('%' + name.upper() + '%')}"
        if borough:
            where += f" AND boro = {soql_string(borough)}"
        if street:
            where += f" AND upper(street) like {soql_string('%' + street.upper() + '%')}"
        return restaurants_from_rows(await self.rows(where, 1000))[:10]

    async def find(
        self, cuisine: str, zipcodes: list[str], grade: str = "A"
    ) -> list[Restaurant]:
        zips = ", ".join(soql_string(z) for z in zipcodes)
        where = f"cuisine_description = {soql_string(cuisine)} AND zipcode in ({zips})"
        found = restaurants_from_rows(await self.rows(where, 5000))
        return [r for r in found if r.grade == grade][:15]

    async def history(self, camis: str, years: int = 3) -> History | None:
        since = (dt.date.today() - dt.timedelta(days=365 * years)).isoformat()
        where = f"camis = {soql_string(camis)} AND inspection_date > {soql_string(since)}"
        rows = await self.rows(where, 1000)
        if not rows:
            return None
        inspections = group_inspections(rows)
        return History(
            restaurant=restaurants_from_rows(rows)[0],
            inspections=inspections,
            pests=count_pests(inspections),
            closures=sum(i.closed for i in inspections),
        )


async def _demo(name: str) -> None:
    async with httpx.AsyncClient(timeout=20) as http:
        data = InspectionData(http)
        found = await data.search(name)
        for r in found:
            print(f"{r.camis}  {r.name} | {r.address}, {r.borough} | grade {r.grade} ({r.grade_date})")
        if found:
            history = await data.history(found[0].camis)
            print(f"\n{history.restaurant.name}: pests {history.pests}, closures {history.closures}")
            for i in history.inspections:
                print(f"  {i.date}  {i.type:<40} score {i.score}  grade {i.grade}  violations {len(i.violations)}")


if __name__ == "__main__":
    import asyncio
    import sys

    asyncio.run(_demo(sys.argv[1] if len(sys.argv) > 1 else "katz"))