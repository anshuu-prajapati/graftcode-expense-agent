"""Expense-tracker AI agent.

Connects to the MCP endpoint that Graftcode Gateway generates for
``services/expense-service`` and lets an LLM call those backend methods
directly. Nothing here knows the tool names or schemas: they are discovered at
runtime with MCP ``tools/list`` and handed to the model as-is.

Providers (set in .env):
    LLM_PROVIDER=groq        LLM_MODEL=openai/gpt-oss-120b   LLM_API_KEY=gsk_...
    LLM_PROVIDER=anthropic   LLM_MODEL=claude-opus-5-5       LLM_API_KEY=sk-ant-...

Usage:
    python agent/agent.py                      # interactive chat
    python agent/agent.py "summarise this month and flag anything odd"
"""

import asyncio
import json
import os
import sys
from datetime import date

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

load_dotenv()

# Windows consoles default to cp1252; model replies often contain Unicode.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

MCP_URL = os.getenv("GRAFTCODE_MCP_URL") or "http://localhost:80/mcp"
PROVIDER = (os.getenv("LLM_PROVIDER") or "groq").strip().lower()
DEFAULT_MODELS = {"groq": "openai/gpt-oss-120b", "anthropic": "claude-opus-5-5"}
MODEL = (os.getenv("LLM_MODEL") or "").strip() or DEFAULT_MODELS.get(PROVIDER, "")
API_KEY = (os.getenv("LLM_API_KEY") or "").strip()
MAX_TOOL_ROUNDS = 10

SYSTEM = (
    "You are a finance assistant for a small team. You manage expenses and vendor "
    "invoices exclusively through the provided tools, which call the live backend. "
    "Never invent records, ids or totals: look them up. Amounts are in the record's "
    "currency. Before deleting anything, state what you will delete. Keep answers "
    "short and use plain tables for lists. Today's date is {today}."
).format(today=date.today().isoformat())


def _log_call(name: str, args: dict) -> None:
    print(f"  -> {name}({args})", flush=True)


def _neutral(prop: dict):
    """Empty value for a parameter the model left out ("" for text, 0 for numbers)."""
    types = prop.get("type", "string")
    types = types if isinstance(types, list) else [types]
    if "string" in types:
        return ""
    if "boolean" in types:
        return False
    return 0


class GatewaySession:
    """Thin proxy over the MCP session.

    Graftcode Gateway binds every method parameter, so an argument the model
    omits would shift the rest. This fills omitted parameters with neutral
    values (the backend treats "" / 0 as "use the default") - driven purely by
    the schemas the gateway publishes, with no per-tool code.
    """

    def __init__(self, session: ClientSession, tools: list):
        self._session = session
        self._props = {t.name: (t.input_schema or {}).get("properties", {}) for t in tools}

    def __getattr__(self, name):
        return getattr(self._session, name)

    async def call_tool(self, name: str, arguments: dict | None = None, *args, **kwargs):
        full = {k: (arguments or {}).get(k, _neutral(p)) for k, p in self._props.get(name, {}).items()}
        _log_call(name, arguments or {})
        return await self._session.call_tool(name, full, *args, **kwargs)


async def _call_mcp_tool(session: "GatewaySession", name: str, args: dict) -> str:
    """Forward one tool call to the Graftcode gateway and return its text output."""
    result = await session.call_tool(name, args)
    text = "\n".join(getattr(c, "text", "") for c in (getattr(result, "content", None) or []))
    if getattr(result, "is_error", False):
        return f"ERROR: {text}"
    return text


# --------------------------------------------------------------------------- Groq
class GroqAgent:
    """Manual tool loop on Groq's chat-completions API (OpenAI-style tool calling)."""

    def __init__(self, session: ClientSession, mcp_tools: list):
        from groq import AsyncGroq

        self.client = AsyncGroq(api_key=API_KEY or None)  # falls back to GROQ_API_KEY
        self.session = session
        self.tools = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description or t.name,
                    # Omitted args are filled by GatewaySession, so nothing is
                    # strictly required from the model's point of view.
                    "parameters": {k: v for k, v in (t.input_schema or {"type": "object",
                                   "properties": {}}).items() if k != "required"},
                },
            }
            for t in mcp_tools
        ]
        self.messages: list = [{"role": "system", "content": SYSTEM}]

    async def ask(self, prompt: str) -> str:
        self.messages.append({"role": "user", "content": prompt})
        for _ in range(MAX_TOOL_ROUNDS):
            resp = await self.client.chat.completions.create(
                model=MODEL, messages=self.messages, tools=self.tools, tool_choice="auto",
            )
            msg = resp.choices[0].message
            if not msg.tool_calls:
                self.messages.append({"role": "assistant", "content": msg.content or ""})
                return msg.content or ""

            self.messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ],
            })
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                    output = await _call_mcp_tool(self.session, tc.function.name, args)
                except Exception as exc:  # report tool failures back to the model
                    output = f"ERROR: {exc}"
                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": output})
        return "Stopped: too many tool calls in one turn."


# ---------------------------------------------------------------------- Anthropic
class AnthropicAgent:
    """Claude via the Anthropic SDK tool runner; MCP tools converted by the SDK helper."""

    def __init__(self, session: ClientSession, mcp_tools: list):
        from anthropic import AsyncAnthropic
        from anthropic.lib.tools.mcp import async_mcp_tool

        self.client = AsyncAnthropic(api_key=API_KEY or None)  # falls back to ANTHROPIC_API_KEY
        self.tools = [async_mcp_tool(t, session) for t in mcp_tools]
        self.history: list = []

    async def ask(self, prompt: str) -> str:
        self.history.append({"role": "user", "content": prompt})
        runner = self.client.beta.messages.tool_runner(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            tools=self.tools,
            messages=list(self.history),
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        last = None
        async for message in runner:
            last = message
            self.history.append(message.to_param())
            if message.stop_reason == "tool_use":
                tool_results = await runner.generate_tool_call_response()
                if tool_results is not None:
                    self.history.append(tool_results)
        if last is None:
            return ""
        if last.stop_reason == "refusal":
            return "Claude declined this request."
        return "".join(b.text for b in last.content if b.type == "text")


AGENTS = {"groq": GroqAgent, "anthropic": AnthropicAgent}


async def main() -> None:
    if PROVIDER not in AGENTS:
        sys.exit(f"LLM_PROVIDER must be one of {', '.join(AGENTS)} (got '{PROVIDER}').")
    fallback_key = {"groq": "GROQ_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}[PROVIDER]
    if not API_KEY and not os.getenv(fallback_key):
        sys.exit("No API key found. Set LLM_API_KEY in .env (and save the file) - "
                 f"or {fallback_key}.")

    print(f"Connecting to Graftcode MCP endpoint at {MCP_URL} ...")
    async with streamable_http_client(MCP_URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            print("Backend methods exposed as tools:", ", ".join(t.name for t in listed.tools))
            print(f"LLM: {PROVIDER} / {MODEL}")

            agent = AGENTS[PROVIDER](GatewaySession(session, listed.tools), listed.tools)
            one_shot = " ".join(sys.argv[1:]).strip()
            if not one_shot:
                print("\nAsk in plain English, e.g. \"Add a $45 Figma invoice FG-901\" or "
                      "\"Anything suspicious this month?\". Type exit to quit.\n")
            while True:
                prompt = one_shot or input("you> ").strip()
                if not prompt:
                    continue
                if prompt.lower() in {"exit", "quit"}:
                    break
                print(f"\n{await agent.ask(prompt)}\n")
                if one_shot:
                    break


def _root_causes(exc: BaseException) -> list:
    if isinstance(exc, BaseExceptionGroup):
        return [c for e in exc.exceptions for c in _root_causes(e)]
    return [exc]


def _friendly(cause: BaseException) -> str | None:
    from mcp.shared.exceptions import MCPError

    if isinstance(cause, MCPError):
        return (f"MCP error from {MCP_URL}: {cause}\n"
                "Check GRAFTCODE_MCP_URL points at the gateway's MCP endpoint "
                "(e.g. http://localhost:80/mcp), not the package-registry URL.")
    status = getattr(cause, "status_code", None)
    if status is not None:  # groq.APIStatusError / anthropic.APIStatusError
        return f"{PROVIDER} API error {status}: {getattr(cause, 'message', cause)}"
    if type(cause).__name__ == "APIConnectionError":
        return f"Could not reach the {PROVIDER} API: {cause}"
    return None


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, EOFError):
        pass
    except BaseException as exc:  # noqa: BLE001 - turn task-group noise into one clear line
        for cause in _root_causes(exc):
            if isinstance(cause, (KeyboardInterrupt, EOFError)):
                continue
            msg = _friendly(cause)
            if msg is None:
                raise
            print(f"\n{msg}")
        sys.exit(1)
