"""The web app: the page, the /ask stream, /mcp for Claude Code, and /healthz."""

import asyncio
import logging
import os
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles

from eats.agent import Agent, TooManySteps
from eats.inspections import InspectionData
from eats.limit import Limiter, client_ip
from eats.llm import DEFAULT_MODEL, WorkersAI, out_of_quota
from eats.mcp_server import build_server

log = logging.getLogger("eats")
STATIC = Path(__file__).parent / "static"
INDEX_HTML = (STATIC / "index.html").read_text()


def create_app(llm: WorkersAI | None = None, http: httpx.AsyncClient | None = None) -> FastAPI:
    if llm is None:
        account, token = os.getenv("CLOUDFLARE_ACCOUNT_ID"), os.getenv("CLOUDFLARE_API_TOKEN")
        if not account or not token:
            raise SystemExit("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN must be set (see app.env)")
        llm = WorkersAI(account, token, os.getenv("CLOUDFLARE_MODEL", DEFAULT_MODEL))
    http = http or httpx.AsyncClient(timeout=20)

    mcp = build_server(InspectionData(http, os.getenv("SODA_APP_TOKEN")))
    agent = Agent(llm, mcp)
    limiter = Limiter(every=20, burst=3)
    # host="0.0.0.0" turns off the SDK's DNS-rebinding check, which otherwise
    # only accepts Host: localhost and would refuse the public hostname.
    mcp_http = mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # A mounted app's own lifespan never runs, so start MCP's session
        # manager here.
        async with mcp.session_manager.run():
            yield
        await http.aclose()
        await llm.http.aclose()

    app = FastAPI(title="Should I eat here?", lifespan=lifespan, docs_url=None, redoc_url=None)

    def rate_limit(request: Request) -> None:
        if not limiter.allow(client_ip(request)):
            raise HTTPException(429, "Too many questions. Try again in a minute.")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return INDEX_HTML

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/ask", response_class=EventSourceResponse, dependencies=[Depends(rate_limit)])
    async def ask(q: str = Query(min_length=2, max_length=300)) -> AsyncIterable[ServerSentEvent]:
        events: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue()

        async def on_step(step: dict) -> None:
            await events.put(ServerSentEvent(event="step", data=step))

        async def work() -> None:
            try:
                answer = await agent.run(q, on_step)
                await events.put(ServerSentEvent(event="answer", data=answer))
            except TooManySteps:
                await events.put(ServerSentEvent(event="error", data="I couldn't settle on an answer. Try asking more specifically."))
            except Exception as err:
                if out_of_quota(err):
                    message = "Today's free AI allowance is used up. Try again tomorrow."
                elif isinstance(err, httpx.TimeoutException):
                    log.warning("ask timed out: %r", q)
                    message = "The question timed out: the AI took too long to respond. Try again, or ask about one restaurant."
                else:
                    log.exception("ask failed: %r", q)
                    message = "Something went wrong. Try again."
                await events.put(ServerSentEvent(event="error", data=message))
            finally:
                await events.put(None)

        task = asyncio.create_task(work())
        try:
            while (event := await events.get()) is not None:
                yield event
        finally:
            task.cancel()  # the visitor left: stop spending quota on them

    # The hero photo. Before the catch-all mount below, so /static wins.
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # Last, so the routes above win: everything else, /mcp included, goes to MCP.
    app.mount("/", mcp_http)
    return app
