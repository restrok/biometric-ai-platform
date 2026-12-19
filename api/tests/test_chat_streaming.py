"""Tests for Loop #10 SSE streaming coach endpoint (/chat/stream)."""

import json
import os
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk

from main import app


def _parse_sse(raw: str) -> list[dict[str, Any]]:
    events = []
    for block in raw.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def test_chat_stream_empty_message_returns_400() -> None:
    with TestClient(app) as tc:
        resp = tc.post("/chat/stream", json={"message": "   "})
        assert resp.status_code == 400


def test_chat_stream_fast_status_emits_meta_tokens_done() -> None:
    class FakeStreamingLLM:
        async def astream(self, msgs: Any) -> AsyncIterator[AIMessageChunk]:
            yield AIMessageChunk(content="**Verdict: GO**")
            yield AIMessageChunk(content=" — good HRV.")

    with (
        patch.dict(os.environ, {"FAST_COACH_MODE": "true"}, clear=False),
        patch("src.tools.retriever.retrieve_biometric_data") as mock_ret,
        patch("src.utils.llm_factory.get_chat_model", return_value=FakeStreamingLLM()),
    ):
        mock_ret.invoke.return_value = {"user_profile": {"display_name": "fsirio"}}
        with TestClient(app) as tc:
            resp = tc.post(
                "/chat/stream",
                json={"message": "provide a status report.", "user_id": "fsirio"},
            )
            assert resp.status_code == 200
            assert resp.headers.get("x-accel-buffering") == "no"
            assert "text/event-stream" in resp.headers["content-type"]

            events = _parse_sse(resp.text)
            types = [e["type"] for e in events]
            assert types[0] == "meta"
            assert events[0]["mode"] == "fast_stream"
            assert "token" in types
            assert types[-1] == "done"
            combined = "".join(e["text"] for e in events if e["type"] == "token")
            assert combined == "**Verdict: GO** — good HRV."


def test_chat_stream_graph_fallback_mode() -> None:
    async def empty_events(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        if False:
            yield {}

    fake_ai = MagicMock()
    fake_ai.type = "ai"
    fake_ai.content = "Workout plan uploaded."
    fake_ai.additional_kwargs = {}

    async def fake_ainvoke(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"messages": [fake_ai]}

    with (
        patch.dict(os.environ, {"FAST_COACH_MODE": "false"}, clear=False),
        patch("main.graph.astream_events", side_effect=empty_events),
        patch("main.graph.ainvoke", side_effect=fake_ainvoke),
        TestClient(app) as tc,
    ):
        resp = tc.post("/chat/stream", json={"message": "upload my plan", "user_id": "fsirio"})
        assert resp.status_code == 200
        events = _parse_sse(resp.text)
        assert events[0]["type"] == "meta"
        assert events[0]["mode"] == "graph_stream"
        assert any(e["type"] == "token" and "Workout plan" in e["text"] for e in events)
        assert events[-1]["type"] == "done"
