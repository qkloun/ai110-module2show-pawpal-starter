"""Thin wrappers around the model so the assistant never talks to an SDK directly.

The real client forces the model to answer through one tool call, so the reply
is always a JSON object matching PROPOSAL_SCHEMA (no free-text parsing).
FakeClient returns canned proposals so tests are free and deterministic.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_MODEL = os.environ.get("PAWPAL_MODEL", "claude-haiku-5-5")
MAX_OUTPUT_TOKENS = 700

PROPOSAL_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": "One plain sentence saying what you understood the owner wants.",
        },
        "actions": {
            "type": "array",
            "description": "Changes to make. Empty if nothing should change.",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string",
                             "enum": ["add_pet", "add_task", "complete_task"]},
                    "pet": {"type": "string", "description": "Pet name."},
                    "species": {"type": "string", "enum": ["dog", "cat", "other"],
                                "description": "add_pet only."},
                    "title": {"type": "string", "description": "Task title."},
                    "duration_minutes": {"type": "integer"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                    "time": {"type": ["string", "null"],
                             "description": "Preferred start, 24-hour HH:MM, or null."},
                    "frequency": {"type": "string", "enum": ["daily", "weekly", "once"]},
                    "critical": {"type": "boolean",
                                 "description": "True for medication or feeding."},
                    "assumption": {"type": "string",
                                   "description": "Anything you guessed, e.g. a duration."},
                },
                "required": ["type", "pet"],
            },
        },
        "questions": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Ask these instead of guessing when the request is unclear.",
        },
    },
    "required": ["summary", "actions"],
}


@dataclass
class LLMResponse:
    """The model's structured proposal plus token usage for cost tracking."""

    proposal: dict
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


class LLMError(Exception):
    """Raised when the model can't be reached or returns no proposal."""


class AnthropicClient:
    """Calls Claude once per request, forcing a single structured tool call."""

    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL) -> None:
        import anthropic  # imported here so the app runs without the package

        self.model = model
        self._client = anthropic.Anthropic(api_key=api_key or os.environ.get(
            "ANTHROPIC_API_KEY"))

    def propose(self, system: str, user: str) -> LLMResponse:
        """Send one request and return the proposal from the forced tool call."""
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
                tools=[{
                    "name": "propose_changes",
                    "description": "Propose changes to the owner's pet-care tasks.",
                    "input_schema": PROPOSAL_SCHEMA,
                }],
                tool_choice={"type": "tool", "name": "propose_changes"},
            )
        except Exception as error:  # network, auth, rate limit, bad model name
            raise LLMError(f"Couldn't reach the AI model ({type(error).__name__}).") \
                from error

        for block in response.content:
            if getattr(block, "type", None) == "tool_use":
                return LLMResponse(
                    proposal=dict(block.input),
                    input_tokens=response.usage.input_tokens,
                    output_tokens=response.usage.output_tokens,
                    model=self.model,
                )
        raise LLMError("The AI model didn't return a proposal.")


class FakeClient:
    """Returns pre-written proposals; records what it was sent. For tests and demos."""

    def __init__(self, proposals: list[dict] | dict) -> None:
        self.proposals = proposals if isinstance(proposals, list) else [proposals]
        self.calls: list[tuple[str, str]] = []
        self.model = "fake"

    def propose(self, system: str, user: str) -> LLMResponse:
        self.calls.append((system, user))
        if not self.proposals:
            raise LLMError("FakeClient has no proposals left.")
        return LLMResponse(proposal=self.proposals.pop(0), model="fake")


def make_client() -> AnthropicClient | None:
    """Return a real client if an API key is set, otherwise None (rule-based mode)."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    try:
        return AnthropicClient()
    except Exception:
        return None
