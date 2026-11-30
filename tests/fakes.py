"""Canned inspection rows and a fake Workers AI, shared by the tests."""

import json
import re

import httpx

from eats.inspections import InspectionData


def row(camis, name, date, itype, score=None, grade=None, code=None, action="Violations were cited in the following area(s).", **extra):
    r = {
        "camis": camis, "dba": name, "boro": "Manhattan", "building": "1", "street": "TEST STREET",
        "zipcode": "10009", "cuisine_description": "Thai", "inspection_date": f"{date}T00:00:00.000",
        "inspection_type": itype, "action": action, "critical_flag": "Critical" if code else "Not Applicable",
    }
    if score is not None:
        r["score"] = str(score)
    if grade:
        r["grade"] = grade
        r["grade_date"] = f"{date}T00:00:00.000"
    if code:
        r["violation_code"] = code
        r["violation_description"] = f"violation {code}"
    r.update(extra)
    return r


# Newest first, like the API returns them.
ROWS = [
    # Sunny Noodle: two clean A inspections.
    row("1", "SUNNY NOODLE", "2026-10-01", "Cycle Inspection / Initial Inspection", 9, "A", "10F"),
    row("1", "SUNNY NOODLE", "2025-09-15", "Cycle Inspection / Initial Inspection", 12, "A", "08A"),
    # Moonlight Diner: an A now, mice twice (once twice in one visit), closed once.
    row("2", "MOONLIGHT DINER", "2026-08-20", "Cycle Inspection / Re-inspection", 10, "A", "04L"),
    row("2", "MOONLIGHT DINER", "2026-07-30", "Cycle Inspection / Initial Inspection", 30, None, "04L"),
    row("2", "MOONLIGHT DINER", "2026-07-30", "Cycle Inspection / Initial Inspection", 30, None, "04L"),
    row("2", "MOONLIGHT DINER", "2026-07-30", "Cycle Inspection / Initial Inspection", 30, None, "04M",
        action="Establishment Closed by DOHMH. Violations were cited in the following area(s) and those requiring immediate action were addressed."),
    # Brand new, never inspected.
    row("3", "NEW SPOT", "1900-01-01", "", action=""),
]


# Cafe Rue Dix's real pattern: an A in January 2025, then an initial inspection
# in October 2026 that scored 37 and issued no grade (a re-inspection decides
# it), plus an administrative visit after it with no score.
PENDING_ROWS = [
    row("4", "CAFE RUE DIX", "2026-10-30", "Administrative Miscellaneous / Initial Inspection"),
    row("4", "CAFE RUE DIX", "2026-10-22", "Cycle Inspection / Initial Inspection", 37, None, "04L"),
    row("4", "CAFE RUE DIX", "2026-10-22", "Cycle Inspection / Initial Inspection", 37, None, "04M"),
    row("4", "CAFE RUE DIX", "2025-01-15", "Cycle Inspection / Initial Inspection", 5, "A", "10F"),
]


class FakeData(InspectionData):
    """Answers every query from its rows, filtered the way the real one would
    be where the tests need it (by camis); candidates() returns every
    restaurant, so the ranking in search() does the filtering."""

    def __init__(self, rows=ROWS):
        self.all = rows
        self.queries = []

    async def rows(self, where, limit):
        self.queries.append(where)
        if "camis = '" in where:
            camis = where.split("camis = '")[1].split("'")[0]
            return [r for r in self.all if r["camis"] == camis and not r["inspection_date"].startswith("1900")]
        if where.startswith("camis in ("):
            ids = set(re.findall(r"'([^']*)'", where))
            return [r for r in self.all if r["camis"] in ids]
        if "inspection_date >" in where:
            return [r for r in self.all if not r["inspection_date"].startswith("1900")]
        return list(self.all)

    async def candidates(self, where, limit=5000):
        self.queries.append(where)
        last: dict[tuple[str, str], str] = {}
        for r in self.all:
            key = (r["camis"], r["dba"])
            last[key] = max(last.get(key, ""), r["inspection_date"])
        return [{"camis": c, "dba": d, "last": t} for (c, d), t in last.items()]


def tool_call(name, args, call_id="c1", as_object=False):
    """One assistant turn calling one tool. as_object sends the arguments as a
    JSON object instead of a string, as some Workers AI models do."""
    return {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": call_id, "type": "function",
                        "function": {"name": name, "arguments": args if as_object else json.dumps(args)}}],
    }


def fake_llm(turns):
    """A WorkersAI whose HTTP calls are answered from turns, in order, by
    httpx.MockTransport instead of Cloudflare. Each request's JSON body is
    saved in .requests."""
    requests = []
    turns = list(turns)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        message = turns.pop(0)
        if isinstance(message, Exception):
            raise message  # e.g. httpx.ReadTimeout: Cloudflare took too long
        if isinstance(message, httpx.Response):
            return message
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "fake",
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": message}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
        })

    from eats.llm import WorkersAI  # here, not at the top: llm.py arrives in milestone 4

    llm = WorkersAI("test-account", "test-token", "fake",
                    http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    llm.requests = requests
    return llm
