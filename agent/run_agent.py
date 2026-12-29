"""Runs one Claude agent within a budget, and records each of its steps in the trace."""

import asyncio
import os
import time
from dataclasses import dataclass, field

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    query,
)

from .privacy import redact
from .tracing import as_text, record_tool


@dataclass
class Run:
    output: dict | None = None
    problem: str | None = None  # Why there is no output, in words for the user.
    cost_usd: float = 0
    cost_known: bool = False
    seen: list[str] = field(default_factory=list)  # Everything Grafana returned.


def why_it_stopped(message: ResultMessage) -> str | None:
    if message.subtype == "error_max_budget_usd":
        return "it reached the spending limit"
    if message.subtype == "error_max_turns":
        return "it used all its steps without finishing"
    if message.api_error_status == 401:
        return "Claude rejected ANTHROPIC_API_KEY"
    if message.api_error_status:
        return f"the Claude API answered with error {message.api_error_status}"
    if message.stop_reason == "refusal":
        return "the model declined the request"
    if message.is_error or message.subtype != "success":
        return f"the agent stopped early ({message.subtype})"
    if not isinstance(message.structured_output, dict):
        return "it gave no answer in the expected form"
    return None


async def _collect(run: Run, prompt: str, options, tracer, span, ask) -> None:
    calls: dict[str, tuple[ToolUseBlock, int]] = {}
    turns: set[str] = set()
    last = time.time_ns()
    async for message in ask(prompt=prompt, options=options):
        now = time.time_ns()
        if isinstance(message, AssistantMessage):
            if message.message_id not in turns:  # One reply can arrive in several messages.
                turns.add(message.message_id)
                usage = message.usage or {}
                tracer.start_span(
                    f"chat {message.model}",
                    start_time=last,
                    attributes={
                        "gen_ai.operation.name": "chat",
                        "gen_ai.response.model": message.model,
                        "gen_ai.usage.input_tokens": usage.get("input_tokens") or 0,
                        "gen_ai.usage.cache_read.input_tokens": usage.get("cache_read_input_tokens") or 0,
                    },
                ).end(now)
            calls.update({b.id: (b, now) for b in message.content if isinstance(b, ToolUseBlock)})
        elif isinstance(message, UserMessage) and isinstance(message.content, list):
            for block in message.content:
                if isinstance(block, ToolResultBlock) and block.tool_use_id in calls:
                    call, started = calls.pop(block.tool_use_id)
                    text = as_text(
                        "\n".join(part.get("text", "") for part in block.content)
                        if isinstance(block.content, list) else block.content or ""
                    )
                    if call.name.startswith("mcp__grafana__") and not block.is_error:
                        run.seen.append(text)
                    record_tool(tracer, call.name, call.input, text, started, now, bool(block.is_error))
        elif isinstance(message, ResultMessage):
            usage = message.usage or {}
            run.cost_known = message.total_cost_usd is not None
            run.cost_usd = message.total_cost_usd or 0
            run.problem = why_it_stopped(message)
            run.output = None if run.problem else message.structured_output
            span.set_attributes({
                "gen_ai.usage.input_tokens": sum(
                    usage.get(name) or 0 for name in
                    ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
                ),
                "gen_ai.usage.output_tokens": usage.get("output_tokens") or 0,
                "agent.cost_usd": run.cost_usd,
                "agent.turns": message.num_turns,
            })
        last = now


def run_agent(
    prompt: str, options: ClaudeAgentOptions, tracer, span, timeout: int, ask=query
) -> Run:
    """Never raises for a failed run: the reason is in `problem`."""
    run = Run()
    # Without this check, the SDK could use your own Claude login instead of the key.
    if not os.environ.get("ANTHROPIC_API_KEY"):
        run.problem, run.cost_known = "ANTHROPIC_API_KEY is not set", True
        return run

    async def limited():
        async with asyncio.timeout(timeout):
            await _collect(run, prompt, options, tracer, span, ask)

    try:
        asyncio.run(limited())
    except TimeoutError:
        run.output, run.problem = None, f"it took longer than {timeout} seconds"
    except Exception as error:  # The SDK raises after some failed results; keep the first reason.
        run.output = None
        run.problem = run.problem or redact(f"{type(error).__name__}: {error}")[:300]
    if run.output is None and not run.problem:
        run.problem = "it ended without a result"
    return run
