"""The web app: /mcp for Claude Code, and /healthz."""

import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

from eats.inspections import InspectionData
from eats.mcp_server import build_server


def create_app(http: httpx.AsyncClient | None = None) -> FastAPI:
    http = http or httpx.AsyncClient(timeout=20)
    mcp = build_server(InspectionData(http, os.getenv("SODA_APP_TOKEN")))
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

    app = FastAPI(title="Should I eat here?", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.get("/", response_class=PlainTextResponse)
    async def index() -> str:
        return "hello from Should I eat here?\n"

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    # Last, so the routes above win: everything else, /mcp included, goes to MCP.
    app.mount("/", mcp_http)
    return app
