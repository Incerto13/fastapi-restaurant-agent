import json

import httpx
from fastapi.testclient import TestClient

import eats.main
from tests.fakes import FakeData, fake_llm, tool_call


def make_client(turns, monkeypatch):
    monkeypatch.setattr(eats.main, "InspectionData", lambda http, token: FakeData())
    app = eats.main.create_app(llm=fake_llm(turns))
    return TestClient(app)


def events(body: str) -> list[tuple[str, object]]:
    out = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if not line.startswith(":"))
        out.append((lines.get("event"), json.loads(lines["data"])))
    return out


ANSWER_TURNS = [
    tool_call("search_restaurants", {"name": "sunny"}),
    tool_call("inspection_history", {"camis": "1"}, "c2"),
    tool_call("answer", {"picks": [{"camis": "1", "verdict": "eat"}], "summary": "Clean."}, "c3"),
]


def test_healthz_and_page(monkeypatch):
    with make_client([], monkeypatch) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert "Should I eat here?" in client.get("/").text


def test_ask_streams_steps_then_answer(monkeypatch):
    with make_client(ANSWER_TURNS, monkeypatch) as client:
        resp = client.get("/ask", params={"q": "Is Sunny Noodle clean?"})
        assert resp.headers["content-type"].startswith("text/event-stream")
        got = events(resp.text)
        assert [e for e, _ in got] == ["step", "step", "answer"]
        assert got[2][1]["cards"][0]["name"] == "SUNNY NOODLE"


def test_quota_error_message(monkeypatch):
    quota = httpx.Response(429, json={"errors": [{"code": 3036, "message": "you have used up your daily free allocation of 10,000 neurons"}]})
    with make_client([quota], monkeypatch) as client:
        got = events(client.get("/ask", params={"q": "anything at all"}).text)
        assert got == [("error", "Today's free AI allowance is used up. Try again tomorrow.")]


def test_limits_and_validation(monkeypatch):
    with make_client(ANSWER_TURNS * 3, monkeypatch) as client:
        codes = [client.get("/ask", params={"q": "Sunny?"}).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        # A different visitor, as CloudFront reports them, has their own bucket.
        other = client.get("/ask", params={"q": "Sunny?"}, headers={"CloudFront-Viewer-Address": "2001:db8::1:4321"})
        assert other.status_code == 200
        # Too long: refused before the agent runs (but it still used a token).
        assert client.get("/ask", params={"q": "x" * 301}, headers={"CloudFront-Viewer-Address": "198.51.100.7:1"}).status_code == 422
        # Too short: one character. Two is enough for a name like "Ix".
        assert client.get("/ask", params={"q": "x"}, headers={"CloudFront-Viewer-Address": "198.51.100.8:1"}).status_code == 422


def test_mcp_mounted(monkeypatch):
    with make_client([], monkeypatch) as client:
        resp = client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream", "Host": "eats.example.com"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["result"]["serverInfo"]["name"] == "nyc-restaurant-inspections"


def test_timeout_message(monkeypatch):
    with make_client([httpx.ReadTimeout("slow")], monkeypatch) as client:
        got = events(client.get("/ask", params={"q": "anything at all"}).text)
        assert got == [("error", "The question timed out: the AI took too long to respond. Try again, or ask about one restaurant.")]
