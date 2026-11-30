"""The verdict rules (eats/verdict.py), on the patterns seen in real records."""

import pytest

from eats.verdict import decide
from tests.fakes import PENDING_ROWS, ROWS, FakeData, row

pytestmark = pytest.mark.anyio

CYCLE_INITIAL = "Cycle Inspection / Initial Inspection"
CYCLE_RE = "Cycle Inspection / Re-inspection"


async def verdict(rows, camis="9"):
    return decide(await FakeData(rows).history(camis))


def visits(*v):
    """Rows for one restaurant from (date, type, score, grade, code) visits."""
    return [row("9", "TEST PLACE", *visit) for visit in v]


async def test_clean_record_is_eat():
    v, reasons = await verdict(ROWS, "1")
    assert v == "eat"
    assert reasons == ["grade A, 9 points at its latest inspection, and no rats, mice, roaches or closures in the last 3 years"]


async def test_closure_and_mice_at_both_is_skip():
    assert await verdict(ROWS, "2") == ("skip", [
        "the Health Department closed it once in the last 3 years",
        "evidence of mice at its latest inspection and of mice and roaches at the one before",
    ])


async def test_c_range_latest_with_an_old_a_is_skip():
    # Cafe Rue Dix: still shows a 2025 A, but scored 37 at its latest inspection.
    v, reasons = await verdict(ROWS + PENDING_ROWS, "4")
    assert v == "skip" and reasons[0] == "its latest inspection scored 37 points (C range)"


async def test_flies_dont_count():
    # Green Streets Salads: flies at both of the last two inspections, an A now.
    v, _ = await verdict(visits(
        ("2026-11-10", CYCLE_RE, 13, "A", "04N"),
        ("2026-08-18", CYCLE_INITIAL, 20, None, "04N"),
    ))
    assert v == "eat"


async def test_roaches_at_both_of_the_last_two_is_skip():
    assert await verdict(visits(
        ("2026-11-10", CYCLE_RE, 12, "A", "04M"),
        ("2026-08-18", CYCLE_INITIAL, 20, None, "04M"),
    )) == ("skip", ["evidence of roaches at its latest inspection and at the one before"])


async def test_rats_at_the_inspection_before_is_think_twice():
    # Katz's: rats at the initial inspection, then an A at the re-inspection.
    assert await verdict(visits(
        ("2026-11-20", CYCLE_RE, 13, "A", "10B"),
        ("2026-07-13", CYCLE_INITIAL, 20, None, "04K"),
    )) == ("think twice", ["evidence of rats at the inspection before the latest"])


async def test_c_range_inspection_before_is_think_twice():
    # LAUT: 36 at the initial inspection, then an A at the re-inspection.
    assert await verdict(visits(
        ("2026-09-03", CYCLE_RE, 12, "A", "10B"),
        ("2026-04-23", CYCLE_INITIAL, 36, None, "10F"),
    )) == ("think twice", ["the inspection before the latest scored 36 points (C range)"])


async def test_older_pests_in_the_last_3_years_are_think_twice():
    assert await verdict(visits(
        ("2026-09-03", CYCLE_INITIAL, 10, "A", "10B"),
        ("2025-09-03", CYCLE_INITIAL, 11, "A", "10F"),
        ("2024-09-03", CYCLE_INITIAL, 12, "A", "04L"),
    )) == ("think twice", ["evidence of mice at 1 inspection in the last 3 years"])


async def test_b_range_latest_is_think_twice():
    v, reasons = await verdict(visits(
        ("2026-10-01", CYCLE_INITIAL, 20, None, "10F"),
        ("2025-10-01", CYCLE_INITIAL, 10, "A", "10F"),
    ))
    assert v == "think twice" and reasons == ["its latest inspection scored 20 points (B range)"]
