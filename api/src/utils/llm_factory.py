import logging
import os
from typing import Any

from google import genai
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from src.utils.config import setup_environment

log = logging.getLogger(__name__)


def get_chat_model(
    model_name: str, temperature: float = 0, **kwargs: Any
) -> ChatGoogleGenerativeAI | ChatOpenAI:
    """
    Modular factory to switch between Google AI Studio and the local Gemini CLI Proxy.
    """
    provider = os.getenv("LLM_PROVIDER", "google").lower()

    # Sanitize kwargs for OpenAI-compatible providers
    if provider != "google":
        if "model_kwargs" in kwargs:
            model_kwargs = kwargs["model_kwargs"].copy()
            # Remove Google-specific parameters
            model_kwargs.pop("automatic_function_calling", None)
            if not model_kwargs:
                kwargs.pop("model_kwargs")
            else:
                kwargs["model_kwargs"] = model_kwargs

    if provider == "proxy":
        proxy_url = os.getenv("LLM_PROXY_URL", "http://172.17.0.1:8000/v1")
        return ChatOpenAI(
            model=model_name,
            base_url=proxy_url,
            api_key=SecretStr(os.getenv("OPENAI_API_KEY") or "none"),
            temperature=temperature,
            **kwargs,
        )
    if provider == "lmstudio":
        lm_studio_url = os.getenv("LM_STUDIO_BASE_URL", "http://localhost:1234/v1")
        return ChatOpenAI(
            model=model_name,
            base_url=lm_studio_url,
            api_key=SecretStr("not-needed"),
            temperature=temperature,
            **kwargs,
        )
    if provider in ("openai", "openrouter"):
        base_url = os.getenv("OPENAI_BASE_URL") or os.getenv("LLM_BASE_URL")
        api_key = os.getenv("OPENAI_API_KEY") or os.getenv("OLLAMA_API_KEY") or "none"
        return ChatOpenAI(
            model=model_name,
            base_url=base_url,
            api_key=SecretStr(api_key),
            temperature=temperature,
            **kwargs,
        )
    if provider == "ollama":
        base_url = os.getenv("OLLAMA_BASE_URL", "https://ollama.com/v1")
        api_key = os.getenv("OLLAMA_API_KEY") or os.getenv("OPENAI_API_KEY") or "ollama"
        return ChatOpenAI(
            model=model_name,
            base_url=base_url,
            api_key=SecretStr(api_key),
            temperature=temperature,
            timeout=kwargs.get("timeout", 120),
            **{k: v for k, v in kwargs.items() if k not in ["timeout"]},
        )
    # For Google, we can pass through extra kwargs like automatic_function_calling
    return ChatGoogleGenerativeAI(
        model=model_name,
        google_api_key=os.getenv("GOOGLE_API_KEY"),
        temperature=temperature,
        **kwargs,
    )


@tool
def list_available_models() -> list[str]:
    """List all available models in the Google GenAI API.

    Useful for diagnostics when a specific model version is deprecated or unavailable.
    """
    setup_environment()
    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        return ["Error: GOOGLE_API_KEY not found in environment."]

    try:
        client = genai.Client(api_key=api_key)
        models = client.models.list()
        return [m.name.replace("models/", "") for m in models if m.name]
    except Exception as e:
        log.error(f"Failed to list models: {e}")
        return [f"Error listing models: {e!s}"]
