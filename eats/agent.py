"""The agent: a loop where the model calls tools until it can answer."""

import json
from collections.abc import Awaitable, Callable

from mcp import Client
from mcp.server.mcpserver import MCPServer

from eats.answer import ANSWER_TOOL, Answer, AnswerError, Seen, check_answer
from eats.llm import WorkersAI

SYSTEM_PROMPT = """You help people in New York City decide whether to eat at a restaurant, using the city's Health Department inspection records.

How to work:
- If they name a restaurant, call search_restaurants. If several locations match, pick the one that fits what they said (borough, street); if you can't tell, give a verdict on each, up to 3.
- If they describe what they want (a cuisine and a neighborhood), turn the neighborhood into ZIP codes and call find_restaurants, then check the most promising few.
- Call inspection_history for every restaurant before you give a verdict on it.
- Finish by calling answer. Never answer in plain text.

Verdicts:
- eat: grade A, and no rats, mice or roaches at the last two inspections.
- think twice: an A or B with pests in its history, or a high score at the last visit.
- skip: grade C, closed by the Health Department, or pests at the last two inspections.

In the summary, say which inspection you're describing ("in March 2026"), mention pests and closures plainly, and don't exaggerate: these are inspection records, not reviews."""


class TooManySteps(Exception):
    """The model used every step without a valid answer."""


OnStep = Callable[[dict], Awaitable[None]]


def to_chat_tool(tool) -> dict:
    """An MCP tool, in the shape the chat completions API wants."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": tool.input_schema,
        },
    }


def parse_args(raw) -> dict:
    """Tool arguments usually arrive as a JSON string, but some Workers AI
    models send an object. Return the object either way."""
    if isinstance(raw, dict):
        return raw
    if raw is None or not str(raw).strip():
        return {}
    args = json.loads(raw)
    if not isinstance(args, dict):
        raise ValueError("arguments must be a JSON object")
    return args


def result_text(result) -> str:
    """What the model reads back from one MCP tool call."""
    if result.structured_content is not None and not result.is_error:
        return json.dumps(result.structured_content)
    return "\n".join(c.text for c in result.content if c.type == "text")


class Agent:
    def __init__(self, llm: WorkersAI, mcp: MCPServer, max_steps: int = 8):
        self.llm = llm
        self.mcp = mcp
        self.max_steps = max_steps

    async def run(self, question: str, on_step: OnStep) -> Answer:
        try:
            async with Client(self.mcp) as client:
                return await self._loop(client, question, on_step)
        except ExceptionGroup as group:
            # The MCP client runs in a task group, which wraps whatever escapes
            # it, sometimes twice. Re-raise the real error so callers can catch it.
            err: BaseException = group
            while isinstance(err, ExceptionGroup) and len(err.exceptions) == 1:
                err = err.exceptions[0]
            raise err from None

    async def _loop(self, client: Client, question: str, on_step: OnStep) -> Answer:
        listed = await client.list_tools()
        tools = [to_chat_tool(t) for t in listed.tools] + [ANSWER_TOOL]
        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]
        seen = Seen()
        input_tokens = output_tokens = 0

        for _ in range(self.max_steps):
            reply = await self.llm.chat(messages, tools)
            input_tokens += reply.input_tokens
            output_tokens += reply.output_tokens
            calls = reply.tool_calls

            if not calls:
                messages.append({"role": "assistant", "content": reply.content or ""})
                messages.append({"role": "user", "content": "Call the answer tool to finish."})
                continue

            # Echo the calls back with the arguments as a JSON string, the
            # shape the API expects to see in history.
            parsed = []
            for call in calls:
                try:
                    args, problem = parse_args(call.arguments), None
                except ValueError as err:
                    args, problem = {}, f"error: {err}"
                parsed.append((call.id, call.name, args, problem))
            messages.append(
                {
                    "role": "assistant",
                    "content": reply.content or "",
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)},
                        }
                        for call_id, name, args, _ in parsed
                    ],
                }
            )

            for call_id, name, args, problem in parsed:
                if problem:
                    content = problem
                elif name == "answer":
                    try:
                        answer = check_answer(args, seen)
                    except AnswerError as err:
                        content = f"error: {err}"
                        await on_step({"tool": "answer", "args": args, "error": str(err)})
                    else:
                        answer.input_tokens = input_tokens
                        answer.output_tokens = output_tokens
                        return answer
                else:
                    await on_step({"tool": name, "args": args})
                    result = await client.call_tool(name, args)
                    if not result.is_error:
                        seen.add(name, result.structured_content)
                    content = result_text(result)
                messages.append({"role": "tool", "tool_call_id": call_id, "content": content})

        raise TooManySteps(f"no valid answer after {self.max_steps} steps")
