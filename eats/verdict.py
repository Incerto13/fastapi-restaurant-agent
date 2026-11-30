"""The verdict on one restaurant, decided by code from its inspection history.

The AI never decides a verdict or writes one: it finds the restaurants, and
these rules judge them, the same way every time.

The strictest rule that matches wins:
  skip:        grade C; the latest inspection scored 28 or more (C range);
               closed by the Health Department in the last 3 years; or rats,
               mice or roaches at both of the last two inspections.
  think twice: the latest inspection scored 14 to 27 (B range); the one
               before it scored 28 or more (C range); grade B; no current
               grade; or rats, mice or roaches at one of the last two
               inspections, or anywhere in the last 3 years.
  eat:         everything else: grade A, a latest score of 13 or less, the
               one before under 28, no rats, mice or roaches and no closures
               in the last 3 years.

Flies are cited often and shown on the card, but don't count.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from eats.inspections import History

Verdict = Literal["eat", "think twice", "skip"]
VERDICTS: tuple[Verdict, ...] = ("eat", "think twice", "skip")

SKIP_SCORE = 28  # C range
THINK_SCORE = 14  # B range
SERIOUS_PESTS = ("rats", "mice", "roaches")


def serious(pests) -> list[str]:
    """The rats, mice and roaches in pests (a list, or a {pest: count} dict)."""
    return [p for p in SERIOUS_PESTS if p in pests]


def times(n: int) -> str:
    return "once" if n == 1 else "twice" if n == 2 else f"{n} times"


def decide(h: History) -> tuple[Verdict, list[str]]:
    """The verdict, and the reasons for it in plain words."""
    latest, previous = h.latest, h.previous
    now = serious(latest.pests) if latest else []
    before = serious(previous.pests) if previous else []

    skip = []
    if h.grade == "C":
        skip.append("its grade is C")
    if latest and latest.score >= SKIP_SCORE:
        skip.append(f"its latest inspection scored {latest.score} points (C range)")
    if h.closures:
        skip.append(f"the Health Department closed it {times(h.closures)} in the last 3 years")
    if now and before:
        if now == before:
            skip.append(f"evidence of {' and '.join(now)} at its latest inspection and at the one before")
        else:
            skip.append(f"evidence of {' and '.join(now)} at its latest inspection and of "
                        f"{' and '.join(before)} at the one before")
    if skip:
        return "skip", skip

    think = []
    if latest is None:
        think.append("it hasn't had a graded inspection in the last 3 years")
    elif latest.score >= THINK_SCORE:
        think.append(f"its latest inspection scored {latest.score} points (B range)")
    elif h.grade_pending:
        think.append("its new grade is still pending")
    if previous and previous.score >= SKIP_SCORE:
        think.append(f"the inspection before the latest scored {previous.score} points (C range)")
    if h.grade == "B":
        think.append("its grade is B")
    elif h.grade != "A" and latest is not None:
        think.append("it has no letter grade yet")
    if now:
        think.append(f"evidence of {' and '.join(now)} at its latest inspection")
    elif before:
        think.append(f"evidence of {' and '.join(before)} at the inspection before the latest")
    else:
        older = serious(h.pests)
        if older:
            think.append("evidence of " + " and ".join(
                f"{p} at {h.pests[p]} inspection{'s' if h.pests[p] != 1 else ''}" for p in older
            ) + " in the last 3 years")
    if think:
        return "think twice", think

    return "eat", [
        f"grade A, {latest.score} points at its latest inspection, and no rats, "
        "mice, roaches or closures in the last 3 years"
    ]
