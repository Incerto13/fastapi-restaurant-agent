"""Say hello to Workers AI: uv run --env-file app.env python -m eats.llmcheck"""

import asyncio
import os

from eats.llm import DEFAULT_MODEL, WorkersAI


async def main() -> None:
    llm = WorkersAI(
        os.environ["CLOUDFLARE_ACCOUNT_ID"],
        os.environ["CLOUDFLARE_API_TOKEN"],
        os.getenv("CLOUDFLARE_MODEL", DEFAULT_MODEL),
    )
    reply = await llm.chat([{"role": "user", "content": "Say hello in five words."}], tools=[])
    print(reply.content)
    print(f"tokens: {reply.input_tokens} in, {reply.output_tokens} out")
    await llm.http.aclose()


if __name__ == "__main__":
    asyncio.run(main())