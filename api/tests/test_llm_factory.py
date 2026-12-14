"""Unit tests for src.utils.llm_factory."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr

from src.utils import llm_factory


class TestGetChatModel:
    def test_google_provider_default_preserves_afc_kwargs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
        monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")

        captured: dict[str, Any] = {}

        def fake_google(**kwargs: Any) -> str:
            captured.update(kwargs)
            return "google-model"

        monkeypatch.setattr(llm_factory, "ChatGoogleGenerativeAI", fake_google)

        res = llm_factory.get_chat_model(
            "gemini-3.1-flash-lite",
            temperature=0.2,
            model_kwargs={"automatic_function_calling": {"disable": True}},
        )
        assert res == "google-model"
        assert captured["model"] == "gemini-3.1-flash-lite"
        assert captured["google_api_key"] == "test-google-key"
        assert captured["temperature"] == 0.2
        assert captured["model_kwargs"] == {"automatic_function_calling": {"disable": True}}

    def test_proxy_provider_strips_afc_and_uses_proxy_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "proxy")
        monkeypatch.setenv("LLM_PROXY_URL", "http://localhost:9000/v1")
        monkeypatch.setenv("OPENAI_API_KEY", "proxy-secret")

        captured: dict[str, Any] = {}

        def fake_openai(**kwargs: Any) -> str:
            captured.update(kwargs)
            return "proxy-model"

        monkeypatch.setattr(llm_factory, "ChatOpenAI", fake_openai)

        res = llm_factory.get_chat_model(
            "gemini-pro",
            model_kwargs={"automatic_function_calling": {"disable": True}},
        )
        assert res == "proxy-model"
        assert captured["base_url"] == "http://localhost:9000/v1"
        assert isinstance(captured["api_key"], SecretStr)
        assert captured["api_key"].get_secret_value() == "proxy-secret"
        assert "model_kwargs" not in captured

    def test_non_google_provider_keeps_other_model_kwargs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "proxy")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        captured: dict[str, Any] = {}
        monkeypatch.setattr(llm_factory, "ChatOpenAI", lambda **kw: captured.update(kw) or "ok")

        llm_factory.get_chat_model(
            "gemini-pro",
            model_kwargs={"automatic_function_calling": {"disable": True}, "top_p": 0.9},
        )
        assert captured["model_kwargs"] == {"top_p": 0.9}
        assert captured["api_key"].get_secret_value() == "none"

    def test_lmstudio_provider_configuration(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "LMStudio")
        monkeypatch.setenv("LM_STUDIO_BASE_URL", "http://127.0.0.1:1234/v1")

        captured: dict[str, Any] = {}
        monkeypatch.setattr(llm_factory, "ChatOpenAI", lambda **kw: captured.update(kw) or "ok")

        res = llm_factory.get_chat_model("qwen2.5", temperature=0.1)
        assert res == "ok"
        assert captured["model"] == "qwen2.5"
        assert captured["base_url"] == "http://127.0.0.1:1234/v1"
        assert captured["api_key"].get_secret_value() == "not-needed"
        assert captured["temperature"] == 0.1

    @pytest.mark.parametrize("provider", ["openai", "openrouter"])
    def test_openai_and_openrouter_providers(
        self, monkeypatch: pytest.MonkeyPatch, provider: str
    ) -> None:
        monkeypatch.setenv("LLM_PROVIDER", provider)
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        monkeypatch.setenv("LLM_BASE_URL", "https://openrouter.ai/api/v1")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-123")

        captured: dict[str, Any] = {}
        monkeypatch.setattr(llm_factory, "ChatOpenAI", lambda **kw: captured.update(kw) or "ok")

        llm_factory.get_chat_model("gpt-4o")
        assert captured["base_url"] == "https://openrouter.ai/api/v1"
        assert captured["api_key"].get_secret_value() == "sk-test-123"

    def test_ollama_provider_default_and_custom_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "ollama")
        monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
        monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        captured: dict[str, Any] = {}
        monkeypatch.setattr(llm_factory, "ChatOpenAI", lambda **kw: captured.update(kw) or "ok")

        llm_factory.get_chat_model("llama3")
        assert captured["base_url"] == "https://ollama.com/v1"
        assert captured["api_key"].get_secret_value() == "ollama"
        assert captured["timeout"] == 120

        captured.clear()
        llm_factory.get_chat_model("llama3", timeout=45, max_tokens=512)
        assert captured["timeout"] == 45
        assert captured["max_tokens"] == 512


class TestListAvailableModels:
    def test_missing_api_key_returns_error_message(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(llm_factory, "setup_environment", lambda: None)
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

        result = llm_factory.list_available_models.invoke({})
        assert result == ["Error: GOOGLE_API_KEY not found in environment."]

    def test_lists_and_strips_model_prefix(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(llm_factory, "setup_environment", lambda: None)
        monkeypatch.setenv("GOOGLE_API_KEY", "fake-key")

        mock_client = MagicMock()
        mock_client.models.list.return_value = [
            SimpleNamespace(name="models/gemini-2.5-flash"),
            SimpleNamespace(name="models/gemini-2.5-pro"),
            SimpleNamespace(name=None),
            SimpleNamespace(name=""),
        ]
        mock_genai_cls = MagicMock(return_value=mock_client)
        monkeypatch.setattr(llm_factory.genai, "Client", mock_genai_cls)

        result = llm_factory.list_available_models.invoke({})
        mock_genai_cls.assert_called_once_with(api_key="fake-key")
        assert result == ["gemini-2.5-flash", "gemini-2.5-pro"]

    def test_client_exception_returns_error_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(llm_factory, "setup_environment", lambda: None)
        monkeypatch.setenv("GOOGLE_API_KEY", "fake-key")

        mock_genai_cls = MagicMock(side_effect=RuntimeError("Network unreachable"))
        monkeypatch.setattr(llm_factory.genai, "Client", mock_genai_cls)

        result = llm_factory.list_available_models.invoke({})
        assert len(result) == 1
        assert "Error listing models: Network unreachable" in result[0]
