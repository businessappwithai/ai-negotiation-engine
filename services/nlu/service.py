"""NLU service: inbound supplier text → validated ContextVector (architecture §7.1).

Security property: the prompt context deliberately excludes reservation
values, weights, and bounds. A prompt-injection attack in supplier text can
at worst corrupt the interpretation — which the deterministic core then
rejects — but can never exfiltrate limits the model was never shown, and
never authorize a concession.
"""
from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import ValidationError

from packages.domain.session import NegotiationSession
from packages.llm.client import LlmClient, LlmError

from .contracts import ContextVector

PROMPT_VERSION = "nlu-interpret-v1"


class NluParseError(Exception):
    """The LLM could not produce a schema-valid interpretation.

    Callers must escalate to a human, never guess."""


class NluService:
    def __init__(self, llm_client: LlmClient, prompts_dir: Path, max_retries: int = 1) -> None:
        self._llm = llm_client
        self._env = Environment(
            loader=FileSystemLoader(str(prompts_dir)),
            undefined=StrictUndefined,
            autoescape=False,
        )
        self._max_retries = max_retries

    async def interpret(self, session: NegotiationSession, inbound_text: str) -> ContextVector:
        prompt = self._env.get_template("nlu/interpret.j2").render(
            transcript=[
                {"direction": m.direction.value, "text": m.raw_text}
                for m in session.transcript[-6:]
            ],
            option_count=len(session.current_meso),
            inbound_text=inbound_text,
        )
        last_error: Exception | None = None
        for _ in range(self._max_retries + 1):
            try:
                raw = await self._llm.structured_completion(
                    prompt, ContextVector.model_json_schema())
                ctx = ContextVector.model_validate(raw)
                ctx.prompt_version = PROMPT_VERSION
                return ctx
            except (ValidationError, LlmError, ValueError) as exc:
                last_error = exc
        raise NluParseError(f"could not interpret supplier message: {last_error}")
