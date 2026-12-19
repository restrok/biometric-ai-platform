"""Tests for Loop #3 analysis pipeline optimizations (persistent DuckDB, cache, routing)."""

import os
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import HumanMessage

from src.agent import graph as graph_module
from src.agent.graph import AgentState, node_memory_extractor, node_router, route_from_retriever
from src.storage.factory import get_storage_engine, reset_storage_engine
from src.tools.retriever import invalidate_retriever_cache, retrieve_biometric_data


def test_persistent_duckdb_reuses_connection_and_returns_dicts(tmp_path: Path) -> None:
    with patch.dict(
        os.environ, {"STORAGE_MODE": "local", "BIOMETRIC_DATA_DIR": str(tmp_path)}, clear=False
    ):
        reset_storage_engine()
        eng = get_storage_engine(mode="local")
        eng.insert_activities(
            "perf_user",
            [
                {
                    "activity_id": "act_1",
                    "activity_name": "Easy Run",
                    "activity_type": "running",
                    "start_time": "2026-12-18T07:00:00Z",
                    "duration_seconds": 1800,
                    "distance_meters": 5000.0,
                    "avg_heart_rate": 140,
                    "trimp": 45.0,
                }
            ],
        )
        conn_before = eng._duckdb_conn  # type: ignore[attr-defined]
        acts = eng.get_recent_activities("perf_user", limit=5)
        conn_after = eng._duckdb_conn  # type: ignore[attr-defined]
        assert conn_before is not None
        assert conn_before is conn_after
        assert len(acts) == 1
        assert isinstance(acts[0], dict)
        assert acts[0]["activity_id"] == "act_1"
        reset_storage_engine()


def test_local_retriever_ttl_cache_and_write_invalidation(tmp_path: Path) -> None:
    invalidate_retriever_cache()
    with patch.dict(
        os.environ,
        {
            "STORAGE_MODE": "local",
            "BIOMETRIC_DATA_DIR": str(tmp_path),
            "RETRIEVER_CACHE_TTL_SECONDS": "60",
        },
        clear=False,
    ):
        reset_storage_engine()
        eng = get_storage_engine(mode="local")
        eng.update_user_profile("cache_user", {"display_name": "V1"})

        with patch(
            "src.tools.retriever._retrieve_biometric_data_local",
            wraps=__import__(
                "src.tools.retriever", fromlist=["_retrieve_biometric_data_local"]
            )._retrieve_biometric_data_local,
        ) as spy:
            r1 = retrieve_biometric_data.invoke({"user_id": "cache_user", "limit": 5})
            r2 = retrieve_biometric_data.invoke({"user_id": "cache_user", "limit": 5})
            assert r1["user_profile"]["display_name"] == "V1"
            assert r2["user_profile"]["display_name"] == "V1"
            assert spy.call_count == 1  # second call served from cache

            # force_reload bypasses cache
            retrieve_biometric_data.invoke(
                {"user_id": "cache_user", "limit": 5, "force_reload": True}
            )
            assert spy.call_count == 2

            # write invalidates cache automatically
            eng.update_user_profile("cache_user", {"display_name": "V2"})
            r3 = retrieve_biometric_data.invoke({"user_id": "cache_user", "limit": 5})
            assert r3["user_profile"]["display_name"] == "V2"
            assert spy.call_count == 3
        reset_storage_engine()
        invalidate_retriever_cache()


def _state(**overrides: Any) -> AgentState:
    base: dict[str, Any] = {
        "messages": [HumanMessage(content="hi")],
        "biometric_context": {},
        "usage_stats": {},
        "intent": "full",
        "loop_count": 0,
        "user_id": "athlete_1",
    }
    base.update(overrides)
    return cast(AgentState, base)


@pytest.mark.parametrize("greeting", ["hola", "Hi!", "Thanks.", "gracias", "ok"])
def test_fast_greeting_pre_router_skips_llm(monkeypatch: pytest.MonkeyPatch, greeting: str) -> None:
    mock_model = MagicMock()
    monkeypatch.setattr(graph_module, "get_chat_model", mock_model)
    result = node_router(_state(messages=[HumanMessage(content=greeting)]))
    assert result["intent"] == "none"
    mock_model.assert_not_called()


def test_memory_extractor_fast_skips_lightweight_intents(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_model = MagicMock()
    monkeypatch.setattr(graph_module, "get_chat_model", mock_model)
    for lightweight in ("none", "sync"):
        out = node_memory_extractor(_state(intent=lightweight))
        assert out["messages"][0].additional_kwargs.get("is_memory_extraction") is True
    mock_model.assert_not_called()


def test_targeted_specialist_routing_reduces_llm_fanout() -> None:
    assert route_from_retriever(_state(intent="sleep")) == ["sleep_recovery"]
    assert route_from_retriever(_state(intent="hrv")) == ["sleep_recovery"]
    assert route_from_retriever(_state(intent="nutrition")) == ["metabolic_nutrition"]
    assert route_from_retriever(_state(intent="activities")) == ["injury_prevention"]


def test_fast_coach_mode_single_pass_and_compact_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAST_COACH_MODE", "true")
    mock_model = MagicMock()
    monkeypatch.setattr(graph_module, "get_chat_model", mock_model)

    # Pure status query skips router LLM
    routed = node_router(_state(messages=[HumanMessage(content="provide a status report.")]))
    assert routed["intent"] == "full"
    assert routed["usage_stats"]["router_rationale"] == "Fast status pre-router"

    # Fast coach mode bypasses specialist fan-out completely
    for intent in ("full", "sleep", "hrv", "nutrition", "activities"):
        assert route_from_retriever(_state(intent=intent)) == "analyzer"

    # Short status query skips memory extractor LLM
    mem_out = node_memory_extractor(
        _state(messages=[HumanMessage(content="provide a status report.")], intent="full")
    )
    assert mem_out["messages"][0].additional_kwargs.get("is_memory_extraction") is True
    mock_model.assert_not_called()

    # Compact JSON strips nulls, empties, and caps memories at 10
    compact = graph_module._compact_context_json(
        {
            "a": 1,
            "b": None,
            "c": {},
            "d": [],
            "semantic_memories": [f"m{i}" for i in range(15)],
        }
    )
    assert '"b"' not in compact
    assert '"c"' not in compact
    assert '"d"' not in compact
    assert '"m14"' not in compact
    assert '"m0"' in compact


def test_garmin_token_writer_falls_back_on_permission_error(tmp_path: Path) -> None:
    import json

    from src.utils.provider_factory import _write_temp_garmin_tokens

    real_open = open

    def flaky_open(file: object, *args: object, **kwargs: object) -> object:
        if ".garminconnect" in str(file):
            raise PermissionError("read-only legacy root token")
        return real_open(file, *args, **kwargs)  # type: ignore[call-overload]

    with (
        patch("builtins.open", side_effect=flaky_open),
        patch("tempfile.gettempdir", return_value=str(tmp_path)),
    ):
        written = _write_temp_garmin_tokens("fsirio", {"di_token": "tok_fallback"})
        assert written.parent == tmp_path
        assert json.loads(written.read_text(encoding="utf-8")) == {"di_token": "tok_fallback"}
