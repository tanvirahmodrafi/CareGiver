"""A fake OpenRouter for tests: an httpx client whose transport answers like the real
/chat/completions endpoint, so the real request building and response handling run without a network."""
from __future__ import annotations

import json

import httpx

from app.domain.extraction.schema import ExtractionResult


def completion(content: str | None, finish_reason: str = "stop", refusal: str | None = None, model: str = "test/model") -> dict:
    return {"id": "gen-test", "model": model, "provider": "TestProvider",
            "choices": [{"index": 0, "finish_reason": finish_reason,
                         "message": {"role": "assistant", "content": content, "refusal": refusal}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150, "cost": 0.0012}}


class FakeOpenRouter:
    """Records every request. `reply` is an ExtractionResult, a dict body, an httpx.Response,
    an exception to raise, or a list of those (one per call)."""

    def __init__(self, reply):
        self.replies = list(reply) if isinstance(reply, list) else None
        self.reply = reply
        self.requests: list[httpx.Request] = []
        self.client = httpx.Client(transport=httpx.MockTransport(self._handle))

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0) if self.replies is not None else self.reply
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        if isinstance(reply, ExtractionResult):
            return httpx.Response(200, json=completion(reply.model_dump_json()))
        return httpx.Response(200, json=reply)


def error(status: int, message: str = "boom") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": status, "message": message}})
