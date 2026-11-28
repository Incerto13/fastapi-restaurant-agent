"""The web app."""

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse


def create_app() -> FastAPI:
    app = FastAPI(title="Should I eat here?")

    @app.get("/", response_class=PlainTextResponse)
    async def index() -> str:
        return "hello from Should I eat here?\n"

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    return app