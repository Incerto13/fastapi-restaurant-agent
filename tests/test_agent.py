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
        tool_call("answer", {"picks": ["2"]}, "c2"),
        tool_call("inspection_history", {"camis": "2"}, "c3"),
        tool_call("answer", {"picks": ["2"]}, "c4"),
    ])
    steps = []

    async def on_step(step):
        steps.append(step)

    answer = await Agent(llm, build_server(FakeData())).run("Is Moonlight Diner ok?", on_step)

    # The verdict and the summary come from the records, not the model.
    [card] = answer.cards
    assert (card.name, card.verdict, card.pests, card.closures) == ("MOONLIGHT DINER", "skip", {"mice": 2, "roaches": 1}, 1)
    assert card.summary == (
        "Skip it: the Health Department closed it once in the last 3 years; "
        "evidence of mice at its latest inspection and of mice and roaches at the one before."
    )
    assert answer.summary == "Moonlight Diner, 1 Test Street, Manhattan. " + card.summary
    assert answer.input_tokens == 400 and answer.output_tokens == 40
    assert [s["tool"] for s in steps] == ["search_restaurants", "answer", "inspection_history"]
    assert "call inspection_history for 2" in steps[1]["error"]
    # The model saw the rejection as a tool result.
    last = llm.requests[-1]["messages"]
    assert [m["role"] for m in last[:2]] == ["system", "user"]
    assert sum("error:" in m.get("content", "") for m in last if m["role"] == "tool") == 1
    # The first call's object arguments were echoed back as a JSON string.
    assert last[2]["tool_calls"][0]["function"]["arguments"] == '{"name": "moonlight"}'
    # Four tools offered: three from MCP, plus answer.
    assert sorted(t["function"]["name"] for t in llm.requests[0]["tools"]) == [
        "answer", "inspection_history", "recommend_restaurants", "search_restaurants"]


async def test_old_style_picks_in_search_order():
    # A model that still sends {"camis", "verdict"} objects: the verdicts it
    # sends are ignored, and the cards come in the order the searches found
    # them (best match first), not the order the model listed them.
    llm = fake_llm([
        tool_call("search_restaurants", {"name": "moonlight"}, "c0"),
        tool_call("search_restaurants", {"name": "sunny"}, "c00"),
        tool_call("inspection_history", {"camis": "2"}, "c1"),
        tool_call("inspection_history", {"camis": "1"}, "c2"),
        tool_call("answer", {"picks": [{"camis": "1", "verdict": "skip"}, {"camis": "2", "verdict": "eat"}],
                             "summary": "made up"}, "c3"),
    ])

    async def on_step(step):
        pass

    answer = await Agent(llm, build_server(FakeData())).run("diners", on_step)
    assert [(c.name, c.verdict) for c in answer.cards] == [("MOONLIGHT DINER", "skip"), ("SUNNY NOODLE", "eat")]
    assert answer.cards[1].summary.startswith("Eat here: grade A, 9 points at its latest inspection")
    assert "made up" not in answer.summary


async def test_made_up_camis_rejected():
    llm = fake_llm([tool_call("answer", {"picks": ["999"]})] * 2)

    async def on_step(step):
        pass

    with pytest.raises(TooManySteps):
        await Agent(llm, build_server(FakeData()), max_steps=2).run("q", on_step)


async def test_search_tool_needs_a_name_or_a_street():
    from mcp import Client

    async with Client(build_server(FakeData())) as client:
        result = await client.call_tool("search_restaurants", {})
    assert result.is_error
    assert "name" in result.content[0].text and "street" in result.content[0].text


async def test_search_tool_takes_a_numeric_building():
    # Models often send the building number as a JSON number.
    from mcp import Client

    from tests.fakes import row

    data = FakeData([row("12", "I X CAFE", "2026-09-09", "Cycle Inspection / Initial Inspection", 10, "A",
                         building="43", street="LINCOLN ROAD")])
    async with Client(build_server(data)) as client:
        result = await client.call_tool("search_restaurants", {"building": 43, "street": "Lincoln Road"})
    assert not result.is_error
    assert data.queries[0] == "building = '43' AND upper(street) like '%LINCOLN%'"


async def test_no_picks_after_reading_a_history_is_rejected():
    # Seen live: the model judged a restaurant in the summary but sent no picks,
    # so the page showed no card.
    llm = fake_llm([
        tool_call("search_restaurants", {"name": "sunny"}, "c0"),
        tool_call("inspection_history", {"camis": "1"}, "c1"),
        tool_call("answer", {"picks": []}, "c2"),
        tool_call("answer", {"picks": ["1"]}, "c3"),
    ])
    steps = []

    async def on_step(step):
        steps.append(step)

    answer = await Agent(llm, build_server(FakeData())).run("Is Sunny Noodle ok?", on_step)
    assert [c.name for c in answer.cards] == ["SUNNY NOODLE"]
    assert "picks can't be empty" in steps[2]["error"]


async def test_no_picks_when_nothing_was_found_is_fine():
    llm = fake_llm([
        tool_call("search_restaurants", {"name": "zzqx"}, "c1"),
        tool_call("answer", {"picks": []}, "c2"),
    ])

    async def on_step(step):
        pass

    answer = await Agent(llm, build_server(FakeData())).run("Is Zzqx clean?", on_step)
    from eats.answer import NOT_FOUND

    assert answer.cards == [] and answer.summary == NOT_FOUND


@pytest.mark.parametrize("given, borough", [("BROOKLYN", "Brooklyn"), ("brooklyn", "Brooklyn"), ("staten  island", "Staten Island"), (None, None), ("", None)])
def test_borough_name_any_case(given, borough):
    from eats.mcp_server import borough_name

    assert borough_name(given) == borough


async def test_search_tool_rejects_an_unknown_borough():
    from mcp import Client

    async with Client(build_server(FakeData())) as client:
        result = await client.call_tool("search_restaurants", {"name": "sunny", "borough": "Jersey City"})
    assert result.is_error and "Manhattan, Brooklyn" in result.content[0].text


# For recommend_restaurants: Sunny Noodle (eat, 9 points), Moonlight Diner and
# Cafe Rue Dix (both skip), plus these two.
def recommend_data():
    from tests.fakes import PENDING_ROWS, ROWS, row

    return FakeData(ROWS + PENDING_ROWS + [
        row("20", "OKAY THAI", "2026-09-01", "Cycle Inspection / Initial Inspection", 12, "A", "10F"),
        row("21", "MOUSE THAI", "2026-09-01", "Cycle Inspection / Initial Inspection", 5, "A", "10F"),
        row("21", "MOUSE THAI", "2025-09-01", "Cycle Inspection / Initial Inspection", 8, "A", "10F"),
        row("21", "MOUSE THAI", "2024-09-01", "Cycle Inspection / Initial Inspection", 9, "A", "04L"),
    ])


async def test_recommend_ranks_and_filters():
    data = recommend_data()
    found = await data.recommend("Thai", ["10009"], grade="A")
    # Skips left out; eat before think twice; lower latest score first.
    assert [(h.restaurant.name, h.verdict) for h in found] == [
        ("SUNNY NOODLE", "eat"), ("OKAY THAI", "eat"), ("MOUSE THAI", "think twice")]
    assert data.queries[0].startswith("cuisine_description = 'Thai' AND zipcode in ('10009') AND inspection_date > ")
    no_mice = await data.recommend("Thai", ["10009"], grade="A", avoid=["mice"])
    assert [h.restaurant.name for h in no_mice] == ["SUNNY NOODLE", "OKAY THAI"]


async def test_recommend_finishes_the_answer_without_the_model():
    llm = fake_llm([
        tool_call("recommend_restaurants", {"cuisine": "Thai", "zipcodes": ["10003", "10009"], "grade": "A", "avoid": ["mice"]}),
    ])
    steps = []

    async def on_step(step):
        steps.append(step)

    answer = await Agent(llm, build_server(recommend_data())).run("Thai in the East Village with an A and no mice", on_step)
    assert len(llm.requests) == 1  # one model call: no picking, no typing IDs
    assert [c.name for c in answer.cards] == ["SUNNY NOODLE", "OKAY THAI"]
    assert answer.summary.startswith("Sunny Noodle, 1 Test Street, Manhattan. Eat here: grade A")


async def test_history_for_an_id_no_search_returned_is_refused():
    # Seen live: the model read histories for IDs it had mistyped or made up.
    llm = fake_llm([
        tool_call("inspection_history", {"camis": "50179379"}, "c1"),
        tool_call("answer", {"picks": []}, "c2"),
    ])
    steps = []

    async def on_step(step):
        steps.append(step)

    await Agent(llm, build_server(FakeData())).run("Is Sunny Noodle ok?", on_step)
    assert "wasn't returned by any search" in steps[0]["error"]
