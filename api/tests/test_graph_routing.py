"""Unit tests for LangGraph routing helpers and node_router in src.agent.graph."""

from typing import Any
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END

from src.agent import graph as graph_module
from src.agent.graph import (
    IntentClassifier,
    get_active_core_model,
    node_router,
    route_after_analysis,
    route_after_data_scientist,
    route_after_tools,
    route_after_validation,
    route_from_retriever,
)


def _base_state(**overrides: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "messages": [HumanMessage(content="How was my run?")],
        "biometric_context": {},
        "usage_stats": {},
        "intent": "full",
        "loop_count": 0,
        "ds_loop_count": 0,
        "user_id": "runner_1",
    }
    state.update(overrides)
    return state


class TestGetActiveCoreModel:
    def test_prefers_core_model_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CORE_MODEL_NAME", "gemini-custom-core")
        monkeypatch.setenv("LLM_MODEL", "gemini-fallback")
        assert get_active_core_model() == "gemini-custom-core"

    def test_falls_back_to_llm_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CORE_MODEL_NAME", raising=False)
        monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
        assert get_active_core_model() == "gpt-4o-mini"

    def test_falls_back_to_module_model_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CORE_MODEL_NAME", raising=False)
        monkeypatch.delenv("LLM_MODEL", raising=False)
        assert get_active_core_model() == graph_module.MODEL_NAME


class TestRouteAfterAnalysis:
    @pytest.mark.parametrize(
        "tool_name",
        [
            "execute_exploratory_query",
            "get_bigquery_schema",
            "execute_exploratory_query_dry_run",
        ],
    )
    def test_exploratory_tools_route_to_data_scientist(self, tool_name: str) -> None:
        ai_msg = AIMessage(
            content="",
            tool_calls=[{"name": tool_name, "args": {}, "id": "tc_1"}],
        )
        state = _base_state(messages=[ai_msg])
        assert route_after_analysis(state) == "data_scientist"  # type: ignore[arg-type]

    def test_regular_tools_route_to_tools(self) -> None:
        ai_msg = AIMessage(
            content="",
            tool_calls=[{"name": "retrieve_biometric_data", "args": {}, "id": "tc_2"}],
        )
        state = _base_state(messages=[ai_msg])
        assert route_after_analysis(state) == "tools"  # type: ignore[arg-type]

    def test_mixed_tools_with_exploratory_route_to_data_scientist(self) -> None:
        ai_msg = AIMessage(
            content="",
            tool_calls=[
                {"name": "retrieve_biometric_data", "args": {}, "id": "tc_1"},
                {"name": "get_bigquery_schema", "args": {}, "id": "tc_2"},
            ],
        )
        state = _base_state(messages=[ai_msg])
        assert route_after_analysis(state) == "data_scientist"  # type: ignore[arg-type]

    def test_no_tool_calls_routes_to_validator(self) -> None:
        ai_msg = AIMessage(content="Great easy run today.")
        state = _base_state(messages=[ai_msg])
        assert route_after_analysis(state) == "validator"  # type: ignore[arg-type]


class TestRouteAfterValidation:
    def test_critical_system_error_retries_analyzer_below_limit(self) -> None:
        err_msg = SystemMessage(content="CRITICAL SYSTEM ERROR: Missing data citation.")
        state = _base_state(messages=[err_msg], loop_count=2)
        assert route_after_validation(state) == "analyzer"  # type: ignore[arg-type]

    def test_critical_system_error_stops_retrying_at_limit(self) -> None:
        err_msg = SystemMessage(content="CRITICAL SYSTEM ERROR: Missing data citation.")
        state = _base_state(messages=[err_msg], loop_count=3)
        assert route_after_validation(state) == "memory_extractor"  # type: ignore[arg-type]

    def test_non_error_system_message_goes_to_memory_extractor(self) -> None:
        sys_msg = SystemMessage(content="Validation passed.")
        state = _base_state(messages=[sys_msg], loop_count=0)
        assert route_after_validation(state) == "memory_extractor"  # type: ignore[arg-type]

    def test_non_system_message_goes_to_memory_extractor(self) -> None:
        ai_msg = AIMessage(content="CRITICAL SYSTEM ERROR mentioned in explanation")
        state = _base_state(messages=[ai_msg], loop_count=0)
        assert route_after_validation(state) == "memory_extractor"  # type: ignore[arg-type]


class TestRouteFromRetriever:
    def test_discovery_intent_routes_to_data_scientist(self) -> None:
        state = _base_state(intent="discovery")
        assert route_from_retriever(state) == "data_scientist"  # type: ignore[arg-type]

    @pytest.mark.parametrize("intent", ["none", "sync", "planning", "profile", "checkin"])
    def test_short_circuit_intents_route_to_analyzer(self, intent: str) -> None:
        state = _base_state(intent=intent)
        assert route_from_retriever(state) == "analyzer"  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        ("intent", "expected"),
        [
            ("sleep", ["sleep_recovery"]),
            ("hrv", ["sleep_recovery"]),
            ("nutrition", ["metabolic_nutrition"]),
            ("activities", ["injury_prevention"]),
            ("full", ["injury_prevention", "sleep_recovery", "metabolic_nutrition"]),
        ],
    )
    def test_biometric_intents_fan_out_to_specialists(
        self, intent: str, expected: list[str]
    ) -> None:
        state = _base_state(intent=intent)
        assert route_from_retriever(state) == expected  # type: ignore[arg-type]

    def test_missing_intent_defaults_to_fan_out(self) -> None:
        state = _base_state()
        state.pop("intent")
        assert route_from_retriever(state) == [  # type: ignore[arg-type]
            "injury_prevention",
            "sleep_recovery",
            "metabolic_nutrition",
        ]


class TestRouteAfterTools:
    def test_no_ai_message_returns_end(self) -> None:
        state = _base_state(messages=[HumanMessage(content="hi")])
        assert route_after_tools(state) == END  # type: ignore[arg-type]

    def test_memory_extractor_tag_returns_end(self) -> None:
        ai_msg = AIMessage(content="", response_metadata={"tags": ["memory_extractor"]})
        tool_msg = ToolMessage(content="saved", tool_call_id="1")
        state = _base_state(messages=[ai_msg, tool_msg])
        assert route_after_tools(state) == END  # type: ignore[arg-type]

    def test_memory_extraction_flag_returns_end(self) -> None:
        ai_msg = AIMessage(content="", additional_kwargs={"is_memory_extraction": True})
        tool_msg = ToolMessage(content="saved", tool_call_id="1")
        state = _base_state(messages=[ai_msg, tool_msg])
        assert route_after_tools(state) == END  # type: ignore[arg-type]

    def test_data_scientist_call_routes_back_to_ds_below_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(graph_module, "DS_MAX_LOOPS", 4)
        ai_msg = AIMessage(content="", additional_kwargs={"is_ds_call": True})
        tool_msg = ToolMessage(content="query ok", tool_call_id="1")
        state = _base_state(messages=[ai_msg, tool_msg], ds_loop_count=2)
        assert route_after_tools(state) == "data_scientist"  # type: ignore[arg-type]

    def test_data_scientist_call_breaks_loop_at_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(graph_module, "DS_MAX_LOOPS", 4)
        ai_msg = AIMessage(content="", additional_kwargs={"is_ds_call": True})
        tool_msg = ToolMessage(content="query ok", tool_call_id="1")
        state = _base_state(messages=[ai_msg, tool_msg], ds_loop_count=4)
        assert route_after_tools(state) == "analyzer"  # type: ignore[arg-type]

    def test_analyzer_tool_call_routes_back_to_analyzer(self) -> None:
        ai_msg = AIMessage(content="")
        tool_msg = ToolMessage(content="tool output", tool_call_id="1")
        state = _base_state(messages=[ai_msg, tool_msg])
        assert route_after_tools(state) == "analyzer"  # type: ignore[arg-type]


class TestRouteAfterDataScientist:
    def test_with_tool_calls_routes_to_tools(self) -> None:
        ai_msg = AIMessage(
            content="",
            tool_calls=[{"name": "execute_exploratory_query", "args": {}, "id": "ds_1"}],
        )
        state = _base_state(messages=[ai_msg])
        assert route_after_data_scientist(state) == "tools"  # type: ignore[arg-type]

    def test_without_tool_calls_routes_to_analyzer(self) -> None:
        ai_msg = AIMessage(content="Summary of statistical findings.")
        state = _base_state(messages=[ai_msg])
        assert route_after_data_scientist(state) == "analyzer"  # type: ignore[arg-type]


class TestNodeRouter:
    @pytest.mark.parametrize(
        "cmd",
        ["/garmin_sync", "/GARMIN_SYNC_FULL", "/garmin_login", "Please sync garmin now"],
    )
    def test_sync_hardcoded_overrides_skip_llm(
        self, monkeypatch: pytest.MonkeyPatch, cmd: str
    ) -> None:
        mock_get_model = MagicMock()
        monkeypatch.setattr(graph_module, "get_chat_model", mock_get_model)
        result = node_router(_base_state(messages=[HumanMessage(content=cmd)]))  # type: ignore[arg-type]
        assert result["intent"] == "sync"
        assert result["loop_count"] == 0
        assert result["ds_loop_count"] == 0
        mock_get_model.assert_not_called()

    def test_data_scientist_role_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock_get_model = MagicMock()
        monkeypatch.setattr(graph_module, "get_chat_model", mock_get_model)
        msg = HumanMessage(content="ROLE: Data Scientist. TASK: Discovery Audit.")
        result = node_router(_base_state(messages=[msg]))  # type: ignore[arg-type]
        assert result["intent"] == "discovery"
        mock_get_model.assert_not_called()

    def test_system_instruction_override_preserves_intent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_get_model = MagicMock()
        monkeypatch.setattr(graph_module, "get_chat_model", mock_get_model)
        msg = HumanMessage(content="SYSTEM INSTRUCTION: Morning check-in.")
        result = node_router(_base_state(messages=[msg], intent="planning"))  # type: ignore[arg-type]
        assert result["intent"] == "planning"
        mock_get_model.assert_not_called()

    def test_llm_classification_pydantic_result(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "google")
        structured = MagicMock()
        structured.invoke.return_value = IntentClassifier(
            intent="sleep", rationale="Asking about sleep score"
        )
        model = MagicMock()
        model.with_structured_output.return_value = structured
        monkeypatch.setattr(graph_module, "get_chat_model", MagicMock(return_value=model))

        result = node_router(
            _base_state(messages=[HumanMessage(content="How was my sleep score?")])  # type: ignore[arg-type]
        )
        assert result["intent"] == "sleep"
        assert result["usage_stats"]["router_rationale"] == "Asking about sleep score"
        model.with_structured_output.assert_called_once_with(IntentClassifier)

    def test_llm_classification_dict_and_openai_method(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "openai")
        structured = MagicMock()
        structured.invoke.return_value = {"intent": "hrv", "rationale": "Overnight HRV"}
        model = MagicMock()
        model.with_structured_output.return_value = structured
        monkeypatch.setattr(graph_module, "get_chat_model", MagicMock(return_value=model))

        result = node_router(
            _base_state(messages=[HumanMessage(content="Check my overnight HRV")])  # type: ignore[arg-type]
        )
        assert result["intent"] == "hrv"
        model.with_structured_output.assert_called_once_with(
            IntentClassifier, method="function_calling"
        )

    def test_security_rationale_forces_none_intent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "google")
        structured = MagicMock()
        structured.invoke.return_value = IntentClassifier(
            intent="full", rationale="Security: Cross-user query detected for Mercedes"
        )
        model = MagicMock()
        model.with_structured_output.return_value = structured
        monkeypatch.setattr(graph_module, "get_chat_model", MagicMock(return_value=model))

        result = node_router(
            _base_state(messages=[HumanMessage(content="Show Mercedes HRV data")])  # type: ignore[arg-type]
        )
        assert result["intent"] == "none"

    def test_llm_exception_falls_back_to_full(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "google")
        model = MagicMock()
        model.with_structured_output.side_effect = RuntimeError("API timeout")
        monkeypatch.setattr(graph_module, "get_chat_model", MagicMock(return_value=model))

        result = node_router(
            _base_state(messages=[HumanMessage(content="Analyze my intervals")])  # type: ignore[arg-type]
        )
        assert result["intent"] == "full"
        assert "API timeout" in result["usage_stats"]["router_rationale"]
