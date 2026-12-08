from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel

from app.core.config import get_settings


def create_chat_model(
    provider: str | None = None,
    model: str | None = None,
    temperature: float = 0.1,
) -> BaseChatModel:
    """Factory multi-provider LLM (Gemini, Groq, OpenRouter) berbasis env var."""
    settings = get_settings()
    active_provider = (provider or settings.llm_provider).lower()
    active_model = model or settings.llm_model

    if active_provider == "gemini":
        if not settings.gemini_api_key.strip():
            raise ValueError(
                "GEMINI_API_KEY belum diisi di .env. Ambil API key gratis di https://aistudio.google.com/"
            )
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=active_model,
            google_api_key=settings.gemini_api_key,
            temperature=temperature,
        )

    if active_provider == "groq":
        if not settings.groq_api_key.strip():
            raise ValueError(
                "GROQ_API_KEY belum diisi di .env. Ambil API key gratis di https://console.groq.com/"
            )
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=active_model,
            groq_api_key=settings.groq_api_key,
            temperature=temperature,
        )

    if active_provider == "openrouter":
        if not settings.openrouter_api_key.strip():
            raise ValueError(
                "OPENROUTER_API_KEY belum diisi di .env. Ambil API key di https://openrouter.ai/"
            )
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=active_model,
            api_key=settings.openrouter_api_key,
            base_url="https://openrouter.ai/api/v1",
            temperature=temperature,
            default_headers={
                "HTTP-Referer": "https://telisik.app",
                "X-Title": "Telisik AI Data Analyst",
            },
        )

    raise ValueError(
        f"Provider LLM '{active_provider}' tidak dikenali. Pilih salah satu: gemini, groq, openrouter."
    )


def extract_message_text(response: Any) -> str:
    """Ekstrak string teks dari berbagai bentuk content LangChain (str atau list of blocks)."""
    content = getattr(response, "content", response)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "\n".join(parts)
    return str(content)
