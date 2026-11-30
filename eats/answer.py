"""The answer tool. The model only says which restaurants it means; code
decides each verdict (eats/verdict.py) and writes the summary from the cards,
so nothing on the page is the model's own words."""

from pydantic import BaseModel

from eats.inspections import History, Restaurant, Violation
from eats.verdict import Verdict, decide

MAX_PICKS = 5

# The model calls this to finish. It isn't an MCP tool: it only exists
# inside the agent loop, so Claude Code never sees it.
ANSWER_TOOL = {
    "type": "function",
    "function": {
        "name": "answer",
        "description": (
            "Finish. picks are the camis IDs of the restaurants the person asked "
            "about, at most 5; call inspection_history for each one first. Use "
            "an empty list if you couldn't find the restaurant they meant. The "
            "verdicts and the summary are written from the inspection records, "
            "not by you."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "picks": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["picks"],
        },
    },
}

NOT_FOUND = (
    "I couldn't find a restaurant matching that. Try its exact name, or add "
    "its street or address."
)


class AnswerError(Exception):
    """The answer broke a rule. The message goes back to the model to fix."""


class Card(BaseModel):
    camis: str
    name: str
    address: str
    borough: str
    cuisine: str
    grade: str | None  # the current letter grade
    grade_date: str | None  # when it was issued
    latest_date: str | None  # the newest graded-program inspection
    latest_type: str | None
    latest_score: int | None
    latest_grade: str | None  # what that inspection issued, if anything
    latest_kind: str | None  # "initial inspection", "re-inspection", ...
    latest_pests: list[str] = []  # rats, mice, roaches, flies cited that day
    latest_violations: list[Violation] = []  # everything cited that day
    previous_date: str | None  # the one before the latest
    previous_kind: str | None
    previous_score: int | None
    previous_grade: str | None
    previous_pests: list[str] = []
    previous_violations: list[Violation] = []
    grade_pending: bool  # it scored 14+ and issued no grade yet
    pests: dict[str, int]
    closures: int
    verdict: Verdict  # decided by eats/verdict.py
    reasons: list[str]  # why, in plain words
    summary: str = ""  # the verdict and reasons as one sentence


class Answer(BaseModel):
    summary: str
    cards: list[Card]
    input_tokens: int = 0
    output_tokens: int = 0


class Seen:
    """Everything the tools returned during one question, by camis."""

    def __init__(self) -> None:
        self.restaurants: dict[str, Restaurant] = {}
        self.histories: dict[str, History] = {}
        self.recommended: list[History] = []
        self.order: list[str] = []  # camis in the order searches ranked them

    def add(self, tool: str, structured: dict) -> None:
        """Record one tool's structured result. A list comes wrapped as
        {"result": [...]}; a single model comes as its own fields."""
        if tool == "search_restaurants":
            for item in structured["result"]:
                r = Restaurant.model_validate(item)
                self.restaurants[r.camis] = r
                if r.camis not in self.order:
                    self.order.append(r.camis)
        elif tool == "recommend_restaurants":
            self.recommended = [History.model_validate(item) for item in structured["result"]]
            for h in self.recommended:
                self.restaurants[h.restaurant.camis] = h.restaurant
                self.histories[h.restaurant.camis] = h
        elif tool == "inspection_history":
            h = History.model_validate(structured)
            self.restaurants[h.restaurant.camis] = h.restaurant
            self.histories[h.restaurant.camis] = h


def pick_ids(picks) -> list[str]:
    """The camis IDs in picks, in order, once each. Accepts ["123"] and, from
    models that still send objects, [{"camis": "123", ...}]."""
    if not isinstance(picks, list):
        raise AnswerError("picks must be a list of camis IDs")
    ids: list[str] = []
    for pick in picks:
        camis = pick.get("camis") if isinstance(pick, dict) else pick
        if not isinstance(camis, (str, int)) or not str(camis).strip():
            raise AnswerError("each pick must be a camis ID string, like \"40732665\"")
        if str(camis).strip() not in ids:
            ids.append(str(camis).strip())
    if len(ids) > MAX_PICKS:
        raise AnswerError(f"at most {MAX_PICKS} picks")
    return ids


def make_card(h: History) -> Card:
    verdict, reasons = decide(h)
    r, latest, previous = h.restaurant, h.latest, h.previous
    return Card(
        camis=r.camis,
        name=r.name,
        address=r.address,
        borough=r.borough,
        cuisine=r.cuisine,
        grade=h.grade,
        grade_date=h.grade_date,
        latest_date=latest.date if latest else None,
        latest_type=latest.type if latest else None,
        latest_score=latest.score if latest else None,
        latest_grade=latest.grade if latest else None,
        latest_kind=latest.kind if latest else None,
        latest_pests=latest.pests if latest else [],
        latest_violations=latest.violations if latest else [],
        previous_date=previous.date if previous else None,
        previous_kind=previous.kind if previous else None,
        previous_score=previous.score if previous else None,
        previous_grade=previous.grade if previous else None,
        previous_pests=previous.pests if previous else [],
        previous_violations=previous.violations if previous else [],
        grade_pending=h.grade_pending,
        pests=h.pests,
        closures=h.closures,
        verdict=verdict,
        reasons=reasons,
        summary=f"{LEAD[verdict]}: {'; '.join(reasons)}.",
    )


def display_name(name: str) -> str:
    """"KATZ'S DELICATESSEN" -> "Katz's Delicatessen"."""
    return " ".join(w[:1].upper() + w[1:].lower() for w in name.split())


LEAD = {"eat": "Eat here", "think twice": "Think twice", "skip": "Skip it"}


def place(c: Card) -> str:
    """"Katz's Delicatessen, 205 East Houston Street, Manhattan"."""
    return f"{display_name(c.name)}, {display_name(c.address)}, {c.borough}"


def summarize(cards: list[Card]) -> str:
    """About the best match only: the first card. The page shows each card's
    own summary when that card is selected."""
    if not cards:
        return NOT_FOUND
    return f"{place(cards[0])}. {cards[0].summary}"


def check_answer(args: dict, seen: Seen) -> Answer:
    ids = pick_ids(args.get("picks"))
    # No picks is right when nothing was found. But once a history was read,
    # that restaurant is what the person asked about.
    if not ids and seen.histories:
        read = ", ".join(seen.histories)
        raise AnswerError(
            f"you read the inspection history for {read}: include it in picks "
            "(picks can't be empty once you've found the restaurant)"
        )
    cards = []
    for camis in ids:
        if camis not in seen.restaurants:
            raise AnswerError(
                f"{camis!r} wasn't returned by any tool; use a camis from "
                "search_restaurants"
            )
        history = seen.histories.get(camis)
        if history is None:
            raise AnswerError(f"call inspection_history for {camis} before answering")
        cards.append(make_card(history))
    # Best match first, as the searches ranked them (exact name, then word,
    # then partial), not in whatever order the model listed them.
    rank = {camis: n for n, camis in enumerate(seen.order)}
    cards.sort(key=lambda c: rank.get(c.camis, len(rank)))
    return Answer(summary=summarize(cards), cards=cards)


def zip_list(zipcodes: list[str]) -> str:
    return zipcodes[0] if len(zipcodes) == 1 else ", ".join(zipcodes[:-1]) + " and " + zipcodes[-1]


def recommended_answer(args: dict, recommended: list[History]) -> Answer:
    """The answer to a described search, all from code: recommend_restaurants
    already chose, judged and ranked the restaurants."""
    cards = [make_card(h) for h in recommended]
    if not cards:
        cuisine = str(args.get("cuisine", "")).strip() or "matching"
        where = zip_list([str(z) for z in args.get("zipcodes") or []]) or "those ZIP codes"
        return Answer(summary=f"No {cuisine} restaurants in {where} fit what you asked for.", cards=[])
    return Answer(summary=summarize(cards), cards=cards)
