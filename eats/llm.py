"""Cloudflare Workers AI: one chat call with tools, over plain HTTPS."""

import httpx
from pydantic import BaseModel

# Supports function calling and runs on the free plan.
DEFAULT_MODEL = "@cf/zai-org/glm-4.7-flash"


class CloudflareError(Exception):
    """A non-200 answer from Cloudflare."""

    def __init__(self, status: int, body: str):
        super().__init__(f"cloudflare: HTTP {status}: {body[:300]}")
        self.status = status
        self.body = body


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict | str | None  # usually a JSON string; some models send an object


class Reply(BaseModel):
    content: str | None
    tool_calls: list[ToolCall]
    input_tokens: int
    output_tokens: int


class WorkersAI:
    def __init__(self, account_id: str, token: str, model: str = DEFAULT_MODEL,
                 http: httpx.AsyncClient | None = None):
        self.url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
        self.headers = {"Authorization": f"Bearer {token}"}
        self.model = model
        self.http = http or httpx.AsyncClient(timeout=45)

    async def chat(self, messages: list[dict], tools: list[dict]) -> Reply:
        resp = await self.http.post(
            self.url,
            headers=self.headers,
            json={"model": self.model, "messages": messages, "tools": tools},
        )
        if resp.status_code != 200:
            raise CloudflareError(resp.status_code, resp.text)
        data = resp.json()
        if not data.get("choices"):
            raise CloudflareError(resp.status_code, f"no choices in {resp.text[:200]}")
        message = data["choices"][0]["message"]
        usage = data.get("usage") or {}
        return Reply(
            content=message.get("content"),
            tool_calls=[
                ToolCall(
                    id=call.get("id") or f"call_{i}",  # every tool result must point at an ID
                    name=call["function"]["name"],
                    arguments=call["function"].get("arguments"),
                )
                for i, call in enumerate(message.get("tool_calls") or [])
            ],
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )


def out_of_quota(err: Exception) -> bool:
    """Cloudflare answers HTTP 429 with code 3036 when the free daily
    allocation is used up. 429 with 3040 means "out of capacity", a retry."""
    return (
        isinstance(err, CloudflareError)
        and err.status == 429
        and ("3036" in err.body or "daily free allocation" in err.body)
    )