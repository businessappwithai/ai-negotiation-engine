"""LLM client abstraction with an Anthropic implementation and a test fake."""
from __future__ import annotations

import json
from collections import deque
from typing import Protocol


class LlmError(RuntimeError):
    pass


class LlmRefusal(LlmError):
    """The model declined the request; the caller must escalate, never guess."""


class LlmClient(Protocol):
    async def structured_completion(self, prompt: str, output_schema: dict) -> dict:
        """Return a JSON object conforming to ``output_schema``."""
        ...


class FakeLlmClient:
    """Deterministic scripted client for tests: enqueue responses in order."""

    def __init__(self) -> None:
        self._queue: deque[dict] = deque()
        self.prompts: list[str] = []

    def enqueue(self, response: dict) -> "FakeLlmClient":
        self._queue.append(response)
        return self

    async def structured_completion(self, prompt: str, output_schema: dict) -> dict:
        self.prompts.append(prompt)
        if not self._queue:
            raise LlmError("FakeLlmClient queue exhausted")
        return self._queue.popleft()


class AnthropicLlmClient:
    """Claude-backed client using structured outputs.

    Uses adaptive thinking (always on for 4.6+ models) and constrains the
    response with ``output_config.format`` so the result is guaranteed to be
    schema-valid JSON. Pydantic's ``model_json_schema()`` output is passed
    through ``_prepare_schema`` to satisfy the structured-outputs subset
    (``additionalProperties: false`` on every object).
    """

    def __init__(self, model: str, client=None,
                 max_tokens: int = 4096) -> None:
        """``model`` has no default on purpose: a hardcoded default model id
        goes stale the moment it's superseded, silently. Callers must name
        the model explicitly (e.g. "claude-opus-5")."""
        if client is None:
            import anthropic  # optional dependency: pip install .[llm]
            client = anthropic.AsyncAnthropic()
        self._client = client
        self._model = model
        self._max_tokens = max_tokens

    async def structured_completion(self, prompt: str, output_schema: dict) -> dict:
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=self._max_tokens,
            thinking={"type": "adaptive"},
            output_config={
                "format": {"type": "json_schema", "schema": _prepare_schema(output_schema)},
            },
            messages=[{"role": "user", "content": prompt}],
        )
        if response.stop_reason == "refusal":
            raise LlmRefusal("model refused the request")
        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise LlmError(f"no text block in response (stop_reason={response.stop_reason})")
        return json.loads(text)


def _prepare_schema(schema: dict) -> dict:
    """Recursively enforce additionalProperties: false and strip unsupported
    numeric/string constraints (structured outputs supports a schema subset)."""
    def walk(node):
        if isinstance(node, dict):
            node = {k: walk(v) for k, v in node.items()
                    if k not in ("minimum", "maximum", "exclusiveMinimum",
                                 "exclusiveMaximum", "multipleOf",
                                 "minLength", "maxLength")}
            if node.get("type") == "object":
                node["additionalProperties"] = False
            return node
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(dict(schema))
