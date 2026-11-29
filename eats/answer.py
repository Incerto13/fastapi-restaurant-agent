"""The answer tool: the model proposes picks and verdicts, this code checks them."""

from typing import Literal

from pydantic import BaseModel

from eats.inspections import History, Restaurant

Verdict = Literal["eat", "think twice", "skip"]
VERDICTS = ("eat", "think twice", "skip")
MAX_PICKS = 5

# The model calls this to finish. It isn't an MCP tool: it only exists
# inside the agent loop, so Claude Code never sees it.
ANSWER_TOOL = {
    "type": "function",
    "function": {
        "name": "answer",
        "description": (
            "Finish with your answer. picks are the restaurants you're giving a "
            "verdict on, by camis ID, best first, at most 5. Call "
            "inspection_history for every pick first. summary is two or three "
            "plain sentences for the person who asked."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "picks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "camis": {"type": "string"},
                            "verdict": {"type": "string", "enum": list(VERDICTS)},
                        },
                        "required": ["camis", "verdict"],
                    },
                },
                "summary": {"type": "string"},
            },
            "required": ["picks", "summary"],
        },
    },
}


class AnswerError(Exception):
    """The answer broke a rule. The message goes back to the model to fix."""


class Card(BaseModel):
    camis: str
    name: str
    address: str
    borough: str
    cuisine: str
    grade: str | None
    last_inspected: str | None
    last_score: int | None
    pests: dict[str, int]
    closures: int
    verdict: Verdict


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

    def add(self, tool: str, structured: dict) -> None:
        """Record one tool's structured result. A list comes wrapped as
        {"result": [...]}; a single model comes as its own fields."""
        if tool in ("search_restaurants", "find_restaurants"):
            for item in structured["result"]:
                r = Restaurant.model_validate(item)
                self.restaurants[r.camis] = r
        elif tool == "inspection_history":
            h = History.model_validate(structured)
            self.restaurants[h.restaurant.camis] = h.restaurant
            self.histories[h.restaurant.camis] = h


def check_answer(args: dict, seen: Seen) -> Answer:
    summary = args.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise AnswerError("summary must be a non-empty string")
    picks = args.get("picks")
    if not isinstance(picks, list) or len(picks) > MAX_PICKS:
        raise AnswerError(f"picks must be a list of at most {MAX_PICKS}")

    cards: list[Card] = []
    for pick in picks:
        if not isinstance(pick, dict):
            raise AnswerError("each pick must be an object with camis and verdict")
        camis, verdict = str(pick.get("camis", "")), pick.get("verdict")
        if camis in (c.camis for c in cards):
            continue
        if camis not in seen.restaurants:
            raise AnswerError(
                f"{camis!r} wasn't returned by any tool; use a camis from "
                "search_restaurants or find_restaurants"
            )
        if verdict not in VERDICTS:
            raise AnswerError(f"verdict for {camis} must be one of {VERDICTS}")
        history = seen.histories.get(camis)
        if history is None:
            raise AnswerError(f"call inspection_history for {camis} before giving a verdict")
        if verdict == "eat" and history.closures:
            raise AnswerError(
                f"{camis} was closed by the Health Department in the last 3 years; "
                "'eat' isn't allowed, use 'think twice' or 'skip'"
            )
        r = history.restaurant
        last = history.inspections[0] if history.inspections else None
        cards.append(
            Card(
                camis=r.camis,
                name=r.name,
                address=r.address,
                borough=r.borough,
                cuisine=r.cuisine,
                grade=r.grade,
                last_inspected=r.last_inspected,
                last_score=last.score if last else None,
                pests=history.pests,
                closures=history.closures,
                verdict=verdict,
            )
        )
    return Answer(summary=summary.strip(), cards=cards)
