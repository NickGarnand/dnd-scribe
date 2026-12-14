"""ClaudeLLM against a mocked HTTP API: checks the exact request we send and that
the streamed JSON answer is validated, without calling the real API."""

from __future__ import annotations

import json

import httpx2 as httpx
import pytest
from pydantic import SecretStr

from scribe.errors import RecapError
from scribe.recap.llm import ClaudeLLM
from scribe.recap.models import Recap
from tests.helpers import sample_recap


def sse(events: list[tuple[str, dict]]) -> bytes:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


def stream_body(text: str, stop_reason: str = "end_turn") -> bytes:
    return sse(
        [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg_1",
                        "type": "message",
                        "role": "assistant",
                        "model": "claude-sonnet-5-5",
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {"input_tokens": 100, "output_tokens": 0},
                    },
                },
            ),
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": text},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                    "usage": {"output_tokens": 50},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
    )


def make_llm(settings, handler) -> ClaudeLLM:
    import anthropic

    settings.anthropic_api_key = SecretStr("sk-ant-test")
    llm = ClaudeLLM(settings)
    llm.client = anthropic.Anthropic(
        api_key="sk-ant-test",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    return llm


def test_request_shape_and_parsing(settings):
    seen = {}
    recap = sample_recap()

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["beta"] = request.headers.get("anthropic-beta", "")
        return httpx.Response(
            200,
            content=stream_body(recap.model_dump_json()),
            headers={"content-type": "text/event-stream"},
        )

    llm = make_llm(settings, handler)
    out = llm.structured(system="sys", prompt="hello", schema=Recap, effort="high")

    assert out == recap
    body = seen["body"]
    assert body["model"] == "claude-sonnet-5-5"
    assert body["stream"] is True
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"]["effort"] == "high"
    # No API structured outputs: the recap schema is too big for its grammar compiler.
    assert "format" not in body["output_config"]
    assert "output_format" not in body
    prompt = body["messages"][0]["content"]
    assert prompt.startswith("hello")
    assert '"play_by_play"' in prompt and "JSON Schema" in prompt
    assert body["fallbacks"] == "default"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "server-side-fallback-2026-07-01" in seen["beta"]
    assert llm.usage["input_tokens"] == 100


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, "rejected the API key"), (404, "wasn't found"), (429, "rate-limiting")],
)
def test_http_errors_are_friendly(settings, status, expected):
    def handler(request):
        return httpx.Response(
            status, json={"type": "error", "error": {"type": "x", "message": "nope"}}
        )

    with pytest.raises(RecapError) as err:
        make_llm(settings, handler).structured(system="s", prompt="p", schema=Recap)
    assert expected in err.value.problem
    assert err.value.fix


def test_truncated_answer_is_explained(settings):
    def handler(request):
        return httpx.Response(
            200,
            content=stream_body('{"title": "x"', "max_tokens"),
            headers={"content-type": "text/event-stream"},
        )

    with pytest.raises(RecapError) as err:
        make_llm(settings, handler).structured(system="s", prompt="p", schema=Recap)
    assert "cut off" in err.value.problem
    assert "RECAP_CHUNK_CHARS" in err.value.fix


def sse_response(text: str, stop_reason: str = "end_turn") -> httpx.Response:
    return httpx.Response(
        200, content=stream_body(text, stop_reason), headers={"content-type": "text/event-stream"}
    )


def test_code_fences_and_chatter_are_tolerated(settings):
    recap = sample_recap()
    text = "Here is the recap:\n```json\n" + recap.model_dump_json() + "\n```"
    llm = make_llm(settings, lambda request: sse_response(text))
    assert llm.structured(system="s", prompt="p", schema=Recap) == recap


def test_invalid_answer_is_retried_with_the_errors(settings):
    recap = sample_recap()
    prompts = []

    def handler(request):
        prompts.append(json.loads(request.content)["messages"][0]["content"])
        if len(prompts) == 1:
            return sse_response('{"title": "Only a title"}')
        return sse_response(recap.model_dump_json())

    out = make_llm(settings, handler).structured(system="s", prompt="p", schema=Recap)
    assert out == recap
    assert len(prompts) == 2
    assert "did not match the schema" in prompts[1]
    assert "tldr: Field required" in prompts[1]


def test_gives_up_after_one_retry(settings):
    calls = []

    def handler(request):
        calls.append(1)
        return sse_response("I can't do JSON today.")

    with pytest.raises(RecapError) as err:
        make_llm(settings, handler).structured(system="s", prompt="p", schema=Recap)
    assert len(calls) == 2
    assert "even after a retry" in err.value.problem


def test_schema_prompt_is_deterministic():
    from scribe.recap.llm import schema_prompt

    # Byte-identical across calls, so the prompt prefix stays cacheable.
    assert schema_prompt(Recap) == schema_prompt(Recap)
