import pytest

from eats.agent import Agent, TooManySteps, parse_args
from eats.mcp_server import build_server
from tests.fakes import FakeData, fake_llm, tool_call

pytestmark = pytest.mark.anyio


def test_parse_args_both_shapes():
    assert parse_args('{"name": "katz"}') == {"name": "katz"}
    assert parse_args({"name": "katz"}) == {"name": "katz"}
    assert parse_args("") == {}
    with pytest.raises(ValueError):
        parse_args("[1, 2]")


async def test_search_history_answer():
    llm = fake_llm([
        tool_call("search_restaurants", {"name": "moonlight"}, as_object=True),
        tool_call("answer", {"picks": [{"camis": "2", "verdict": "eat"}], "summary": "Fine."}, "c2"),
        tool_call("inspection_history", {"camis": "2"}, "c3"),
        tool_call("answer", {"picks": [{"camis": "2", "verdict": "eat"}], "summary": "Fine."}, "c4"),
        tool_call("answer", {"picks": [{"camis": "2", "verdict": "think twice"}], "summary": "An A now, but mice twice."}, "c5"),
    ])
    steps = []

    async def on_step(step):
        steps.append(step)

    answer = await Agent(llm, build_server(FakeData())).run("Is Moonlight Diner ok?", on_step)

    assert answer.summary == "An A now, but mice twice."
    [card] = answer.cards
    assert (card.name, card.verdict, card.pests, card.closures) == ("MOONLIGHT DINER", "think twice", {"mice": 2, "roaches": 1}, 1)
    assert answer.input_tokens == 500 and answer.output_tokens == 50
    assert [s["tool"] for s in steps] == ["search_restaurants", "answer", "inspection_history", "answer"]
    assert "call inspection_history for 2" in steps[1]["error"]
    assert "'eat' isn't allowed" in steps[3]["error"]
    # The model saw both rejections as tool results.
    last = llm.requests[-1]["messages"]
    assert [m["role"] for m in last[:2]] == ["system", "user"]
    assert sum("error:" in m.get("content", "") for m in last if m["role"] == "tool") == 2
    # The first call's object arguments were echoed back as a JSON string.
    assert last[2]["tool_calls"][0]["function"]["arguments"] == '{"name": "moonlight"}'
    # Four tools offered: three from MCP, plus answer.
    assert sorted(t["function"]["name"] for t in llm.requests[0]["tools"]) == [
        "answer", "find_restaurants", "inspection_history", "search_restaurants"]


async def test_made_up_camis_rejected():
    llm = fake_llm([tool_call("answer", {"picks": [{"camis": "999", "verdict": "eat"}], "summary": "x"})] * 2)

    async def on_step(step):
        pass

    with pytest.raises(TooManySteps):
        await Agent(llm, build_server(FakeData()), max_steps=2).run("q", on_step)
