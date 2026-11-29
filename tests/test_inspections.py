import pytest

from eats.inspections import count_pests, group_inspections, restaurants_from_rows, soql_string
from tests.fakes import ROWS, FakeData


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


@pytest.mark.anyio
async def test_search_filters_by_street():
    data = FakeData()
    await data.search("joe's pizza", "Manhattan", "carmine")
    assert data.queries == [
        "upper(dba) like '%JOE''S PIZZA%' AND boro = 'Manhattan' AND upper(street) like '%CARMINE%'"
    ]
