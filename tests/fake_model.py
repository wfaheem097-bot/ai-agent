"""Scripted offline Model for testing orchestration without calling OpenAI."""
from __future__ import annotations

import json
import uuid
from typing import Any, Callable, Union

from agents import Model, ModelResponse, Usage
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText

Step = Union[str, list, Callable[[list], Any]]


def call(name: str, **args: Any) -> ResponseFunctionToolCall:
    return ResponseFunctionToolCall(id=f"fc_{uuid.uuid4().hex[:8]}", call_id=f"call_{uuid.uuid4().hex[:8]}",
                                    name=name, arguments=json.dumps(args), type="function_call", status="completed")


def say(text: str) -> ResponseOutputMessage:
    return ResponseOutputMessage(id=f"msg_{uuid.uuid4().hex[:8]}", role="assistant", status="completed", type="message",
                                 content=[ResponseOutputText(text=text, type="output_text", annotations=[])])


class ScriptedModel(Model):
    """Each get_response() pops the next scripted step for this agent.
    A step is a str (final text), a list of output items, or a callable(input)->list."""

    registry: dict[str, "ScriptedModel"] = {}

    def __init__(self, agent_name: str, steps: list[Step] | None = None):
        self.agent_name = agent_name
        self.steps = list(steps or [])
        self.seen_tools: list[set[str]] = []
        self.inputs: list[Any] = []
        ScriptedModel.registry[agent_name] = self

    async def get_response(self, system_instructions, input, model_settings, tools, output_schema, handoffs, tracing, *,
                           previous_response_id=None, conversation_id=None, prompt=None) -> ModelResponse:
        self.seen_tools.append({getattr(t, "name", str(t)) for t in tools} | {h.tool_name for h in handoffs})
        self.inputs.append(input)
        if not self.steps:
            raise AssertionError(f"{self.agent_name}: no scripted step left")
        step = self.steps.pop(0)
        if callable(step):
            step = step(input)
        items = [say(step)] if isinstance(step, str) else (step if isinstance(step, list) else [step])
        return ModelResponse(output=items, usage=Usage(), response_id=None)

    def stream_response(self, *a, **kw):  # pragma: no cover
        raise NotImplementedError
