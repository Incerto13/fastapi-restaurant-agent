"""The agent: a loop where the model calls tools until it can answer."""

import json
from collections.abc import Awaitable, Callable

from mcp import Client
from mcp.server.mcpserver import MCPServer

from eats.answer import ANSWER_TOOL, Answer, AnswerError, Seen, check_answer, recommended_answer
from eats.llm import WorkersAI

SYSTEM_PROMPT = """You help people in New York City look up restaurants in the city's Health Department inspection records. Your job is only to find the restaurants they mean. You don't judge them or write the answer: each restaurant's verdict comes from fixed rules (inspection_history's verdict and reasons), and the page writes the summary from the records.

How to work:
- If they name a restaurant, call search_restaurants with the name exactly as they wrote it: don't shorten or change it ("green streets" stays "green streets"), and leave out words that aren't the name ("on Houston" is a street, not part of the name). If several locations match, pick the one that fits what they said (borough, street); if you can't tell, pick each, up to 3.
- If they give an address, pass the building number and street to search_restaurants, with the name if they gave one.
- If every search result's match is "partial", none of them is the place they asked about: call answer with no picks.
- If they describe what they want (a cuisine and a neighborhood), turn the neighborhood into ZIP codes and call recommend_restaurants once, with grade if they asked for one and avoid for any pests they want to avoid. That finishes the answer: don't call anything after it.
- Call inspection_history for every restaurant you pick.
- Finish by calling answer with the picks' camis IDs. Never answer in plain text."""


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


def unknown_camis(args: dict, seen: Seen, question: str) -> str | None:
    """The camis in an inspection_history call, if no search returned it and
    the person didn't type it themselves; otherwise None."""
    camis = str(args.get("camis", "")).strip()
    if camis in seen.restaurants or (camis and camis in question):
        return None
    return camis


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
                elif name == "inspection_history" and (camis := unknown_camis(args, seen, question)):
                    # Seen live: the model mistyped or made up IDs. Only look
                    # up restaurants a search actually returned.
                    content = (f"error: {camis!r} wasn't returned by any search; use a camis "
                               "from search_restaurants")
                    await on_step({"tool": name, "args": args, "error": content[7:]})
                else:
                    await on_step({"tool": name, "args": args})
                    result = await client.call_tool(name, args)
                    if not result.is_error:
                        seen.add(name, result.structured_content)
                        if name == "recommend_restaurants":
                            # Code chose and judged these: nothing left for the model to do.
                            answer = recommended_answer(args, seen.recommended)
                            answer.input_tokens = input_tokens
                            answer.output_tokens = output_tokens
                            return answer
                    content = result_text(result)
                messages.append({"role": "tool", "tool_call_id": call_id, "content": content})

        raise TooManySteps(f"no valid answer after {self.max_steps} steps")
