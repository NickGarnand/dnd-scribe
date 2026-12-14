"""Thin wrapper around the Anthropic SDK for structured (JSON) responses.

Everything Claude-specific lives here, so the recap logic can be tested with a
fake, and so error handling is in one place: every failure becomes a RecapError
with a plain-English fix.

Why not the API's structured outputs (``output_format``)? That feature compiles
the JSON schema into a grammar, and our recap schema (eight sections, nested
scenes, enums, memory updates) is bigger than the API allows: it fails with
"The compiled grammar is too large". So instead the schema goes into the prompt,
and the answer is validated with pydantic here. If it doesn't validate, Claude
gets one retry with the exact validation errors, which fixes the rare slip.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Protocol, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from scribe.config import Settings
from scribe.errors import RecapError

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Server-side fallback: if the model declines a request for policy reasons (a
# grim horror campaign can trip a classifier), the API re-runs it on a fallback
# model inside the same call instead of returning nothing.
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# One retry with the validation errors fixes nearly every bad answer; more than
# that just burns tokens on a prompt that isn't working.
MAX_ATTEMPTS = 2

JSON_INSTRUCTIONS = """

Reply with a single JSON object and nothing else: no Markdown code fences and no
text before or after it. It must match this JSON Schema exactly (every listed
field present, enums spelled as given; use an empty list when there is nothing
to report):

{schema}"""


def schema_prompt(schema: type[BaseModel]) -> str:
    """The JSON instructions appended to a prompt. Deterministic, so caching works."""
    return JSON_INSTRUCTIONS.format(
        schema=json.dumps(schema.model_json_schema(), separators=(",", ":"), sort_keys=True)
    )


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def extract_json(text: str) -> str:
    """Pull the JSON object out of a reply, tolerating code fences or a stray sentence."""
    text = _FENCE.sub("", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        return text
    return text[start : end + 1]


class StructuredLLM(Protocol):
    def structured(
        self, *, system: str, prompt: str, schema: type[T], effort: str = "medium"
    ) -> T: ...


class ClaudeLLM:
    def __init__(self, settings: Settings) -> None:
        self.model = settings.recap_model
        # The SDK already retries rate limits, overloads and network blips (with
        # backoff); 4 retries rides out short outages during a long recap.
        self.client = anthropic.Anthropic(
            api_key=settings.require_anthropic_key(), max_retries=4, timeout=600
        )
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}

    def structured(self, *, system: str, prompt: str, schema: type[T], effort: str = "medium") -> T:
        full_prompt = prompt + schema_prompt(schema)
        last_error: ValidationError | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            request = full_prompt
            if last_error is not None:
                # A fresh request (not a multi-turn reply) keeps the cached prefix and
                # avoids replaying thinking blocks; the errors tell Claude what to fix.
                request += (
                    "\n\nYour previous answer did not match the schema. Fix these problems:\n"
                    + _short_errors(last_error)
                )
            text = self._call(system=system, prompt=request, effort=effort)
            try:
                return schema.model_validate_json(extract_json(text))
            except ValidationError as exc:
                last_error = exc
                log.warning(
                    "Claude's answer didn't match %s (attempt %d/%d): %s",
                    schema.__name__,
                    attempt,
                    MAX_ATTEMPTS,
                    _short_errors(exc),
                )
        raise RecapError(
            "Claude's answer couldn't be read as a recap, even after a retry.",
            "Click 'Process again'. If it keeps happening, lower RECAP_CHUNK_CHARS in .env.",
        ) from last_error

    def _call(self, *, system: str, prompt: str, effort: str) -> str:
        """One streamed request. Returns the reply text; maps every API failure to a RecapError."""
        try:
            # Streaming avoids HTTP timeouts on long outputs; we only need the
            # final message, which the helper accumulates for us.
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=32_000,
                # The system prompt is identical for every call of a session, so it
                # is cached and only billed in full once.
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": prompt}],
                thinking={"type": "adaptive"},
                output_config={"effort": effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as stream:
                message = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise RecapError(
                "Claude rejected the API key.",
                "Check ANTHROPIC_API_KEY in .env (create a new key at "
                "https://console.anthropic.com/settings/keys), then click 'Process again'.",
            ) from exc
        except anthropic.PermissionDeniedError as exc:
            raise RecapError(
                f"This API key can't use {self.model}.",
                "Check the key's workspace permissions in the Anthropic Console, or set "
                "RECAP_MODEL to a model your key can use.",
            ) from exc
        except anthropic.NotFoundError as exc:
            raise RecapError(
                f"The model '{self.model}' wasn't found.",
                "Fix RECAP_MODEL in .env (the default is claude-sonnet-5-5).",
            ) from exc
        except anthropic.RateLimitError as exc:
            raise RecapError(
                "Claude is rate-limiting this API key right now.",
                "Wait a few minutes and click 'Process again'; finished parts are kept.",
            ) from exc
        except anthropic.BadRequestError as exc:
            msg = str(exc)
            if "credit" in msg.lower() or "billing" in msg.lower():
                raise RecapError(
                    "Your Anthropic account is out of credit.",
                    "Add credit at https://console.anthropic.com/settings/billing, then process again.",
                ) from exc
            raise RecapError(f"Claude rejected the request: {msg}") from exc
        except anthropic.APIConnectionError as exc:
            raise RecapError(
                "Couldn't reach Claude.",
                "Check your internet connection, then click 'Process again'.",
            ) from exc
        except anthropic.APIStatusError as exc:
            raise RecapError(
                f"Claude returned an error ({exc.status_code}).",
                "This is usually temporary. Wait a minute and click 'Process again'.",
            ) from exc

        self._track_usage(message)
        if message.stop_reason == "refusal":
            raise RecapError(
                "Claude declined to summarize this part of the session.",
                "This can happen with very graphic content. Try again, or set RECAP_MODEL "
                "to a different model.",
            )
        if message.stop_reason == "max_tokens":
            raise RecapError(
                "Claude's answer was cut off because it was too long.",
                "Lower RECAP_CHUNK_CHARS in .env so each part is smaller, then process again.",
            )
        text = "".join(
            block.text for block in message.content if getattr(block, "type", None) == "text"
        )
        if not text.strip():
            raise RecapError("Claude returned an empty answer.", "Click 'Process again'.")
        return text

    def _track_usage(self, message) -> None:
        usage = getattr(message, "usage", None)
        if usage is None:
            return
        for key in self.usage:
            self.usage[key] += getattr(usage, key, 0) or 0
        log.info(
            "Claude call: %s in / %s out tokens (cached: %s)",
            usage.input_tokens,
            usage.output_tokens,
            getattr(usage, "cache_read_input_tokens", 0),
        )


def _short_errors(exc: ValidationError, limit: int = 10) -> str:
    """Validation errors as short lines like ``dm_notes.pacing: Field required``."""
    lines = [
        f"- {'.'.join(str(p) for p in err['loc']) or '(root)'}: {err['msg']}"
        for err in exc.errors()[:limit]
    ]
    if len(exc.errors()) > limit:
        lines.append(f"- …and {len(exc.errors()) - limit} more")
    return "\n".join(lines)
