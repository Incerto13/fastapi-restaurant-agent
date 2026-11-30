"""NYC restaurant inspection results, read live from NYC Open Data.

Dataset 43nn-pn8j has one row per violation cited, so an inspection with
four violations is four rows. Every row repeats the restaurant's details.
"""

import datetime as dt
import re
from typing import Literal

import httpx
from pydantic import BaseModel

from eats.verdict import Verdict, decide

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


Match = Literal["exact", "word", "partial", "address"]


class SearchResult(Restaurant):
    # How the name matched what was asked: "exact" (the whole name), "word"
    # (whole words of it, e.g. "IX" in "I X CAFE"), "partial" (letters inside
    # a longer word, e.g. "IX" in "BAR SIX"), or "address" (found by address,
    # whatever its name).
    match: Match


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


class LatestInspection(BaseModel):
    """An inspection with a score (administrative visits have none): the
    latest one, or the one before it."""

    date: str
    type: str
    score: int
    grade: str | None  # None (or the city's Z/P "grade pending") if it issued no letter
    kind: str = ""  # "initial inspection", "re-inspection", ... for people
    pests: list[str] = []  # the pests cited at this visit
    violations: list[Violation] = []  # everything cited at this visit


class History(BaseModel):
    restaurant: Restaurant
    inspections: list[Inspection]  # newest first
    pests: dict[str, int]  # {"mice": 2} = mice cited at 2 inspections
    closures: int
    # The letter grade can be older than the latest inspection: an initial
    # inspection scoring 14 or more issues no grade, and a re-inspection weeks
    # later decides it. Until then the city's newest grade is the old one.
    grade: str | None  # the current letter grade (A, B or C)
    grade_date: str | None  # when that grade was issued
    latest: LatestInspection | None
    previous: LatestInspection | None  # the scored inspection before latest
    grade_pending: bool  # the latest inspection scored 14+ and issued no grade yet
    # The facts above in plain sentences, written by code, so the model doesn't
    # have to work out which inspection is the latest from the list.
    facts: str = ""
    # Decided by code (eats/verdict.py), not by the model.
    verdict: Verdict | None = None
    reasons: list[str] = []


def kind(inspection_type: str) -> str:
    """"Cycle Inspection / Re-inspection" -> "re-inspection"."""
    t = inspection_type.lower()
    if "re-inspection" in t or "reinspection" in t:
        return "re-inspection"
    if "initial" in t:
        return "initial inspection"
    return t.split(" / ")[-1] if t else "inspection"


def gradable(inspection_type: str) -> bool:
    """Only these programs issue letter grades. Others (Inter-Agency Task
    Force, Administrative, Smoke-Free Air Act, ...) can score 0 with no grade,
    which would hide the real inspection before; they still count toward the
    3-year pest and closure totals."""
    t = inspection_type.lower()
    return t.startswith("cycle inspection") or t.startswith("pre-permit (operational)")


def scored(inspections: list[Inspection], n: int = 2) -> list[LatestInspection]:
    """The newest n gradable inspections that have a score (inspections are
    newest first)."""
    found = []
    for i in inspections:
        if i.score is not None and gradable(i.type):
            pests = sorted({PESTS[v.code] for v in i.violations if v.code in PESTS})
            found.append(LatestInspection(
                date=i.date, type=i.type, score=i.score, grade=i.grade, kind=kind(i.type), pests=pests,
                violations=i.violations,
            ))
            if len(found) == n:
                break
    return found


def latest_scored(inspections: list[Inspection]) -> LatestInspection | None:
    """The newest inspection that has a score."""
    found = scored(inspections, 1)
    return found[0] if found else None


def band(score: int) -> str:
    """The letter a score falls in: 0-13 A, 14-27 B, 28+ C."""
    return "A" if score <= 13 else "B" if score <= 27 else "C"


def describe(i: LatestInspection, label: str, pending: bool) -> str:
    """One sentence about one scored inspection."""
    if i.grade in ("A", "B", "C"):
        graded = f"graded {i.grade}"
    elif pending:
        graded = "no grade issued yet (a re-inspection decides it)"
    else:
        graded = "no grade issued"
    pests = f" Pests cited: {', '.join(i.pests)}." if i.pests else " No pests cited."
    return f"{label}: {i.date}, {i.kind}, {i.score} points ({band(i.score)} range), {graded}.{pests}"


def history_facts(h: History, years: int) -> str:
    """The card's facts as sentences: what the summary may talk about."""
    out = []
    if h.grade:
        same = h.latest is not None and h.latest.date == h.grade_date
        out.append(f"Current letter grade: {h.grade}, issued {h.grade_date}"
                   + (" at the latest inspection." if same else "."))
    else:
        out.append(f"No letter grade in the last {years} years.")
    if h.latest:
        out.append(describe(h.latest, "Latest inspection", h.grade_pending))
    if h.previous:
        out.append(describe(h.previous, "The inspection before", False))
    if h.pests:
        counts = ", ".join(f"{p} at {n} inspection{'s' if n != 1 else ''}" for p, n in h.pests.items())
        out.append(f"Pests over the last {years} years: {counts}.")
    else:
        out.append(f"No pests cited in the last {years} years.")
    if h.closures:
        out.append(f"Closed by the Health Department {h.closures} time{'s' if h.closures != 1 else ''} in the last {years} years.")
    return " ".join(out)


def is_grade_pending(latest: LatestInspection | None, grade_date: str | None) -> bool:
    """True when the latest inspection is newer than the current grade and
    decided no grade: it scored 14 or more (a re-inspection will grade it), or
    the city marked it Z or P ("grade pending")."""
    if latest is None or latest.grade in ("A", "B", "C"):
        return False
    if grade_date is not None and latest.date <= grade_date:
        return False
    return latest.score >= 14 or latest.grade in ("Z", "P")


# ── matching names and streets ──────────────────────────────────────────────

def normalize(text: str) -> str:
    """Uppercase letters and digits only: "I.X." -> "IX", "Katz's" -> "KATZS"."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def words(text: str) -> list[str]:
    """"KATZ'S DELICATESSEN" -> ["KATZ", "S", "DELICATESSEN"]."""
    return re.findall(r"[A-Z0-9]+", text.upper())


def name_match(query: str, name: str) -> Literal["exact", "word", "partial"] | None:
    """How a normalized query matches a restaurant name, ignoring case, spaces
    and punctuation. "word": some run of the name's words, joined, is the
    query, so "IX" matches "I X CAFE" and "KATZ" matches "KATZ'S DELICATESSEN".
    "partial": the letters are only inside a longer word ("IX" in "BAR SIX")."""
    if not query:
        return None
    flat = normalize(name)
    if flat == query:
        return "exact"
    ws = words(name)
    for start in range(len(ws)):
        joined = ""
        for w in ws[start:]:
            joined += w
            if joined == query:
                return "word"
            if len(joined) >= len(query):
                break
    return "partial" if query in flat else None


def loose_like(query: str) -> str:
    """A SoQL LIKE pattern with % between the letters ("IX" -> "%I%X%"), so
    the query finds a name however it's spaced or punctuated. name_match then
    keeps the real matches."""
    return "%" + "%".join(query) + "%"


# Words a visitor may write differently from the data ("Rd" vs "ROAD", "E" vs
# "EAST"), so they're left out of the street match.
STREET_SUFFIXES = {
    "STREET", "ST", "AVENUE", "AVE", "AV", "ROAD", "RD", "BOULEVARD", "BLVD",
    "PLACE", "PL", "DRIVE", "DR", "LANE", "LN", "PARKWAY", "PKWY", "TERRACE",
    "TER", "COURT", "CT", "EAST", "E", "WEST", "W", "NORTH", "N", "SOUTH", "S",
}


def street_terms(street: str) -> list[str]:
    """The words that identify a street: "Lincoln Rd" -> ["LINCOLN"],
    "E Houston St" -> ["HOUSTON"], "6th Ave" -> ["6"]. If every word is a
    suffix or direction ("Avenue A" keeps "A"; "West Street" keeps both), all
    the words are kept."""
    ws = [re.sub(r"^(\d+)(ST|ND|RD|TH)$", r"\1", w) for w in words(street)]
    core = [w for w in ws if w not in STREET_SUFFIXES]
    return core or ws


def street_where(street: str) -> str:
    """SoQL conditions matching every term of the street. A number must be a
    whole word, so "6" matches "6 AVENUE" but not "16 STREET"."""
    conds = []
    for t in street_terms(street):
        if t.isdigit():
            conds.append(
                f"(upper(street) like {soql_string(t + ' %')}"
                f" OR upper(street) like {soql_string('% ' + t + ' %')})"
            )
        else:
            conds.append(f"upper(street) like {soql_string('%' + t + '%')}")
    return " AND ".join(conds)


MATCH_RANK = {"exact": 0, "word": 1, "partial": 2, "address": 3}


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


def keep(ranked: dict, candidate: dict, match: Match) -> None:
    """Record a search candidate, keeping each camis's best match. A camis can
    appear under two names if it was renamed."""
    camis, last = candidate["camis"], candidate.get("last", "")
    best = (MATCH_RANK[match], last, match)
    if camis not in ranked or best[0] < ranked[camis][0]:
        ranked[camis] = best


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

    async def candidates(self, where: str, limit: int = 5000) -> list[dict]:
        """One row per (camis, name) matching where, with its newest inspection
        date as "last": a few hundred small rows where rows() would return
        every violation."""
        params = {
            "$select": "camis, dba, max(inspection_date) AS last",
            "$where": where,
            "$group": "camis, dba",
            "$limit": limit,
        }
        resp = await self.http.get(DATASET_URL, params=params, headers=self.headers)
        resp.raise_for_status()
        return resp.json()

    async def search(
        self,
        name: str | None = None,
        borough: Borough | None = None,
        building: str | None = None,
        street: str | None = None,
    ) -> list[SearchResult]:
        """Up to 10 restaurants, best match first. By name (ignoring case,
        spaces and punctuation), by address (building and street), or both.
        With a name and a street, if nothing matches the name better than
        "partial", the address alone decides."""
        query = normalize(name or "")
        if name is not None and name.strip() and not query:
            raise ValueError("the name needs at least one letter or digit")
        terms = street_terms(street) if street else []
        if not query and not terms:
            raise ValueError("give a restaurant name, or a street (with the building number if known)")

        place = []
        if borough:
            place.append(f"boro = {soql_string(borough)}")
        if building and building.strip():
            place.append(f"building = {soql_string(building.strip().upper())}")
        if terms:
            place.append(street_where(street))

        ranked: dict[str, tuple[int, str, Match]] = {}  # camis -> (rank, last, match)
        if query:
            where = " AND ".join([f"upper(dba) like {soql_string(loose_like(query))}", *place])
            for c in await self.candidates(where):
                match = name_match(query, c.get("dba", ""))
                if match:
                    keep(ranked, c, match)
            if terms and not any(m in ("exact", "word") for _, _, m in ranked.values()):
                ranked = {}  # the name didn't match here: go by the address
        if not ranked and terms:
            for c in await self.candidates(" AND ".join(place)):
                keep(ranked, c, "address")

        # Best match first, then the most recently inspected.
        order = sorted(ranked, key=lambda camis: ranked[camis][1], reverse=True)
        order = sorted(order, key=lambda camis: ranked[camis][0])[:10]
        if not order:
            return []
        ids = ", ".join(soql_string(c) for c in order)
        found = {r.camis: r for r in restaurants_from_rows(await self.rows(f"camis in ({ids})", 5000))}
        return [
            SearchResult(**found[c].model_dump(), match=ranked[c][2]) for c in order if c in found
        ]

    async def recommend(
        self,
        cuisine: str,
        zipcodes: list[str],
        grade: str | None = None,
        avoid: list[str] = (),
        limit: int = 5,
        years: int = 3,
    ) -> list[History]:
        """The best restaurants of one cuisine in some ZIP codes, judged by
        the verdict rules: no "skip"s, none whose current grade isn't grade
        (if given), none with an avoided pest in the last 3 years. Best
        verdict first, then lowest latest score. One query for all of them."""
        zips = ", ".join(soql_string(z) for z in zipcodes)
        where = (
            f"cuisine_description = {soql_string(cuisine)} AND zipcode in ({zips}) "
            f"AND inspection_date > {soql_string(since(years))}"
        )
        by_camis: dict[str, list[dict]] = {}
        for r in await self.rows(where, 50000):
            by_camis.setdefault(r["camis"], []).append(r)
        fits = []
        for rows in by_camis.values():
            h = history_from_rows(rows, years)
            if h.verdict == "skip" or (grade and h.grade != grade):
                continue
            if any(p in h.pests for p in avoid):
                continue
            fits.append(h)
        order = {"eat": 0, "think twice": 1}
        fits.sort(key=lambda h: (order[h.verdict], h.latest.score if h.latest else 99))
        return fits[:limit]

    async def history(self, camis: str, years: int = 3) -> History | None:
        where = f"camis = {soql_string(camis)} AND inspection_date > {soql_string(since(years))}"
        rows = await self.rows(where, 1000)
        return history_from_rows(rows, years) if rows else None


def since(years: int) -> str:
    return (dt.date.today() - dt.timedelta(days=365 * years)).isoformat()


def history_from_rows(rows: list[dict], years: int = 3) -> History:
    """One restaurant's History from its rows (newest first)."""
    inspections = group_inspections(rows)
    restaurant = restaurants_from_rows(rows)[0]
    last_two = scored(inspections, 2)
    latest = last_two[0] if last_two else None
    history = History(
        restaurant=restaurant,
        inspections=inspections,
        pests=count_pests(inspections),
        closures=sum(i.closed for i in inspections),
        grade=restaurant.grade,
        grade_date=restaurant.grade_date,
        latest=latest,
        previous=last_two[1] if len(last_two) > 1 else None,
        grade_pending=is_grade_pending(latest, restaurant.grade_date),
    )
    history.facts = history_facts(history, years)
    history.verdict, history.reasons = decide(history)
    return history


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