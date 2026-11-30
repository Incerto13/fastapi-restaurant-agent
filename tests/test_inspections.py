import pytest

from eats.inspections import (
    LatestInspection,
    count_pests,
    group_inspections,
    is_grade_pending,
    name_match,
    normalize,
    restaurants_from_rows,
    soql_string,
    street_terms,
    street_where,
)
from tests.fakes import PENDING_ROWS, ROWS, FakeData, row


def test_soql_string_doubles_quotes():
    assert soql_string("JOE'S") == "'JOE''S'"


def test_restaurants_one_per_camis_with_latest_grade():
    found = {r.camis: r for r in restaurants_from_rows(ROWS)}
    assert list(found) == ["1", "2", "3"]
    assert found["1"].grade == "A" and found["1"].grade_date == "2026-10-01"
    assert found["2"].grade == "A" and found["2"].last_inspected == "2026-08-20"
    assert found["3"].grade is None and found["3"].last_inspected is None
    assert found["1"].address == "1 TEST STREET"


def test_group_inspections_one_per_visit():
    visits = group_inspections([r for r in ROWS if r["camis"] == "2"])
    assert [(v.date, v.score, v.grade, len(v.violations)) for v in visits] == [
        ("2026-08-20", 10, "A", 1),
        ("2026-07-30", 30, None, 3),
    ]
    assert [v.closed for v in visits] == [False, True]


def test_group_inspections_skips_never_inspected():
    assert group_inspections([r for r in ROWS if r["camis"] == "3"]) == []


def test_count_pests_counts_visits_not_rows():
    visits = group_inspections([r for r in ROWS if r["camis"] == "2"])
    assert count_pests(visits) == {"mice": 2, "roaches": 1}
    assert count_pests(group_inspections([r for r in ROWS if r["camis"] == "1"])) == {}


# ── grade vs. latest inspection ─────────────────────────────────────────────

@pytest.mark.anyio
async def test_history_grade_pending_after_an_ungraded_high_score():
    h = await FakeData(ROWS + PENDING_ROWS).history("4")
    assert (h.grade, h.grade_date) == ("A", "2025-01-15")
    # The administrative visit (no score) is skipped: latest is the 37.
    assert (h.latest.date, h.latest.score, h.latest.grade) == ("2026-10-22", 37, None)
    assert h.grade_pending is True


@pytest.mark.anyio
async def test_history_graded_at_latest_inspection_is_not_pending():
    h = await FakeData().history("1")
    assert (h.grade, h.grade_date, h.latest.date, h.latest.grade) == ("A", "2026-10-01", "2026-10-01", "A")
    assert h.grade_pending is False


def test_low_ungraded_score_is_not_pending():
    # Some inspection types never issue a grade; a low score there isn't "pending".
    latest = LatestInspection(date="2026-05-01", type="Inter-Agency Task Force / Initial Inspection", score=0, grade=None)
    assert is_grade_pending(latest, "2025-01-15") is False
    high = latest.model_copy(update={"score": 30})
    assert is_grade_pending(high, "2025-01-15") is True
    assert is_grade_pending(high.model_copy(update={"score": 5, "grade": "Z"}), "2025-01-15") is True


# ── matching names and streets ──────────────────────────────────────────────

def test_normalize_ignores_case_spaces_and_punctuation():
    assert normalize("I.X.") == normalize("i x") == normalize("IX") == "IX"
    assert normalize("Katz's") == "KATZS"


@pytest.mark.parametrize("query, name, expected", [
    ("IX", "IX", "exact"),
    ("IX", "I X CAFE", "word"),
    ("IX", "BAR SIX", "partial"),
    ("IX", "CAFE RUE DIX", "partial"),
    ("KATZ", "KATZ'S DELICATESSEN", "word"),
    ("KATZS", "KATZ'S DELICATESSEN", "word"),
    ("JOESPIZZA", "JOE'S PIZZA", "exact"),
    ("IX", "SUNNY NOODLE", None),
])
def test_name_match(query, name, expected):
    assert name_match(query, name) == expected


@pytest.mark.parametrize("street, terms", [
    ("Lincoln Rd", ["LINCOLN"]),
    ("E Houston St", ["HOUSTON"]),
    ("6th Ave", ["6"]),
    ("Broadway", ["BROADWAY"]),
    ("Avenue A", ["A"]),
    ("West Street", ["WEST", "STREET"]),
])
def test_street_terms(street, terms):
    assert street_terms(street) == terms


def test_street_where_numbers_are_whole_words():
    assert street_where("6th Ave") == "(upper(street) like '6 %' OR upper(street) like '% 6 %')"
    assert street_where("Carmine St") == "upper(street) like '%CARMINE%'"


SEARCH_ROWS = [
    row("10", "BAR SIX", "2026-10-26", "Cycle Inspection / Initial Inspection", 5, "A"),
    row("11", "CAFE RUE DIX", "2026-10-22", "Cycle Inspection / Initial Inspection", 37),
    row("12", "I X CAFE", "2026-09-09", "Cycle Inspection / Initial Inspection", 10, "A",
        building="43", street="LINCOLN ROAD", boro="Brooklyn"),
    row("13", "SUNNY NOODLE", "2026-08-01", "Cycle Inspection / Initial Inspection", 9, "A"),
]


@pytest.mark.anyio
async def test_search_ranks_word_matches_before_partial_ones():
    data = FakeData(SEARCH_ROWS)
    found = await data.search("Ix")
    # I X CAFE first though inspected least recently; then the partial
    # matches, newest first; SUNNY NOODLE doesn't match at all.
    assert [(r.name, r.match) for r in found] == [
        ("I X CAFE", "word"), ("BAR SIX", "partial"), ("CAFE RUE DIX", "partial"),
    ]
    assert data.queries[0] == "upper(dba) like '%I%X%'"
    assert data.queries[1].startswith("camis in (")


@pytest.mark.anyio
async def test_search_by_address_only():
    data = FakeData([r for r in SEARCH_ROWS if r["camis"] == "12"])
    found = await data.search(building="43", street="Lincoln Rd", borough="Brooklyn")
    assert [(r.name, r.match) for r in found] == [("I X CAFE", "address")]
    assert data.queries[0] == "boro = 'Brooklyn' AND building = '43' AND upper(street) like '%LINCOLN%'"


@pytest.mark.anyio
async def test_search_falls_back_to_address_when_the_name_only_partly_matches():
    # Asked for "Ix" at 43 Lincoln Road, but the only name the name query finds
    # there merely contains the letters, so a second query by address decides.
    data = FakeData([r for r in SEARCH_ROWS if r["camis"] == "11"])
    found = await data.search("Ix", building="43", street="Lincoln Road")
    assert [(r.name, r.match) for r in found] == [("CAFE RUE DIX", "address")]
    assert data.queries[:2] == [
        "upper(dba) like '%I%X%' AND building = '43' AND upper(street) like '%LINCOLN%'",
        "building = '43' AND upper(street) like '%LINCOLN%'",
    ]


@pytest.mark.anyio
async def test_search_filters_by_street():
    data = FakeData()
    await data.search("joe's pizza", "Manhattan", street="carmine st")
    assert data.queries[0] == (
        "upper(dba) like '%J%O%E%S%P%I%Z%Z%A%' AND boro = 'Manhattan' AND upper(street) like '%CARMINE%'"
    )


@pytest.mark.anyio
@pytest.mark.parametrize("kwargs", [{}, {"name": "  "}, {"name": "'.'"}, {"street": "  "}])
async def test_search_needs_a_name_or_a_street(kwargs):
    with pytest.raises(ValueError):
        await FakeData().search(**kwargs)


@pytest.mark.anyio
async def test_history_previous_inspection_and_facts():
    # Moonlight Diner: an initial inspection scoring 30 (closed, mice and
    # roaches), then a re-inspection scoring 10 that issued the A.
    h = await FakeData().history("2")
    assert (h.latest.date, h.latest.kind, h.latest.score, h.latest.pests) == ("2026-08-20", "re-inspection", 10, ["mice"])
    assert (h.previous.date, h.previous.kind, h.previous.score, h.previous.grade) == ("2026-07-30", "initial inspection", 30, None)
    assert h.previous.pests == ["mice", "roaches"]
    assert h.facts == (
        "Current letter grade: A, issued 2026-08-20 at the latest inspection. "
        "Latest inspection: 2026-08-20, re-inspection, 10 points (A range), graded A. Pests cited: mice. "
        "The inspection before: 2026-07-30, initial inspection, 30 points (C range), no grade issued. Pests cited: mice, roaches. "
        "Pests over the last 3 years: mice at 2 inspections, roaches at 1 inspection. "
        "Closed by the Health Department 1 time in the last 3 years."
    )


@pytest.mark.anyio
async def test_history_facts_when_the_grade_is_pending():
    h = await FakeData(ROWS + PENDING_ROWS).history("4")
    assert h.facts.startswith(
        "Current letter grade: A, issued 2025-01-15. "
        "Latest inspection: 2026-10-22, initial inspection, 37 points (C range), "
        "no grade issued yet (a re-inspection decides it). Pests cited: mice, roaches. "
        "The inspection before: 2025-01-15, initial inspection, 5 points (A range), graded A."
    )


@pytest.mark.anyio
async def test_task_force_visits_are_not_the_inspection_before():
    # Katz's real pattern: an initial inspection scoring 20 with rats and
    # flies, then an Inter-Agency Task Force visit scoring 0 (these never
    # grade), then the re-inspection that issued the A. "The one before" is
    # the 20, not the 0; the task force visit still counts toward pest totals.
    rows = [
        row("8", "KATZ", "2026-11-20", "Cycle Inspection / Re-inspection", 13, "A", "10B"),
        row("8", "KATZ", "2026-09-30", "Inter-Agency Task Force / Initial Inspection", 0,
            action="No violations were recorded at the time of this inspection."),
        row("8", "KATZ", "2026-07-13", "Cycle Inspection / Initial Inspection", 20, None, "04K"),
        row("8", "KATZ", "2026-07-13", "Cycle Inspection / Initial Inspection", 20, None, "04N"),
    ]
    h = await FakeData(rows).history("8")
    assert (h.latest.date, h.latest.score) == ("2026-11-20", 13)
    assert (h.previous.date, h.previous.score, h.previous.pests) == ("2026-07-13", 20, ["flies", "rats"])
