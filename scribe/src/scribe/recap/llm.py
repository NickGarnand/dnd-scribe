"""Thin wrapper around the Anthropic SDK for structured (JSON) responses.

Everything Claude-specific lives here, so the recap logic can be tested with a
fake, and so error handling is in one place: every failure becomes a RecapError
with a plain-English fix.
"""

from __future__ import annotations

import logging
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
                output_format=schema,
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as stream:
                message = stream.get_final_message()
        except ValidationError as exc:
            # The SDK parses the JSON as the stream ends. Invalid JSON almost always
            # means the answer was cut off at max_tokens.
            raise RecapError(
                "Claude's answer was cut off or incomplete, so it couldn't be read.",
                "Lower RECAP_CHUNK_CHARS in .env so each part is smaller, then process again.",
            ) from exc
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
        parsed = getattr(message, "parsed_output", None)
        if parsed is None:
            raise RecapError("Claude's answer couldn't be read as a recap.", "Process again.")
        return parsed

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
