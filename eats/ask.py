"""Ask one question from the terminal: uv run python -m eats.ask "Is Katz's clean?" """

import asyncio
import os
import sys

import httpx

from eats.agent import Agent
from eats.inspections import InspectionData
from eats.llm import DEFAULT_MODEL, WorkersAI
from eats.mcp_server import build_server


async def main(question: str) -> None:
    account, token = os.getenv("CLOUDFLARE_ACCOUNT_ID"), os.getenv("CLOUDFLARE_API_TOKEN")
    if not account or not token:
        sys.exit("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN must be set (see app.env)")
    async with httpx.AsyncClient(timeout=20) as http:
        mcp = build_server(InspectionData(http, os.getenv("SODA_APP_TOKEN")))
        llm = WorkersAI(account, token, os.getenv("CLOUDFLARE_MODEL", DEFAULT_MODEL), http)
        agent = Agent(llm, mcp)

        async def on_step(step: dict) -> None:
            print(f"step: {step['tool']} {step['args']}" + (f"  REJECTED: {step['error']}" if "error" in step else ""))

        answer = await agent.run(question, on_step)
    print(f"\n{answer.summary}\n")
    for card in answer.cards:
        print(f"  [{card.verdict}] {card.name}, {card.address} ({card.borough}): grade {card.grade}, pests {card.pests or 'none'}, closures {card.closures}")
    print(f"\ntokens: {answer.input_tokens} in, {answer.output_tokens} out")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit('usage: uv run python -m eats.ask "your question"')
    asyncio.run(main(sys.argv[1]))
