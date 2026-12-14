"""ClaudeLLM against a mocked HTTP API: checks the exact request we send and that
streamed structured output is parsed, without calling the real API."""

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
    assert body["output_config"]["format"]["type"] == "json_schema"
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
