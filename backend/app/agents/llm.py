from dataclasses import dataclass
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel

from app.core.config import get_settings


@dataclass(frozen=True, slots=True)
class ModelCatalogEntry:
    provider: str
    model: str
    label: str
    tag: str


MODEL_CATALOG: tuple[ModelCatalogEntry, ...] = (
    ModelCatalogEntry("gemini", "gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite", "Cepat · Default"),
    ModelCatalogEntry("gemini", "gemini-3.1-flash-lite", "Gemini 3.1 Flash Lite", "Ringan"),
    ModelCatalogEntry("gemini", "gemini-3.6-flash", "Gemini 3.6 Flash", "Mendalam"),
    ModelCatalogEntry("groq", "llama-3.3-70b-versatile", "Llama 3.3 70B (Groq)", "Groq"),
    ModelCatalogEntry("groq", "qwen/qwen3-32b", "Qwen 3 32B (Groq)", "Groq"),
    ModelCatalogEntry("openrouter", "openrouter/free", "OpenRouter Free Router", "OpenRouter"),
)


def is_provider_configured(provider: str) -> bool:
    settings = get_settings()
    key_map = {
        "gemini": settings.gemini_api_key,
        "groq": settings.groq_api_key,
        "openrouter": settings.openrouter_api_key,
    }
    return bool(key_map.get(provider.lower(), "").strip())


def list_catalog_models() -> list[dict[str, Any]]:
    """Kembalikan daftar model untuk dropdown UI lengkap dengan status ketersediaan API key."""
    settings = get_settings()
    entries = list(MODEL_CATALOG)

    # Jika model default di .env belum ada di katalog bawaan, tetap sertakan di posisi atas
    if not any(
        e.provider == settings.llm_provider and e.model == settings.llm_model for e in entries
    ):
        entries.insert(
            0,
            ModelCatalogEntry(
                settings.llm_provider,
                settings.llm_model,
                f"{settings.llm_model} ({settings.llm_provider})",
                "Default",
            ),
        )

    return [
        {
            "provider": e.provider,
            "model": e.model,
            "label": e.label,
            "tag": e.tag,
            "available": is_provider_configured(e.provider),
        }
        for e in entries
    ]


def validate_requested_model(provider: str, model: str) -> tuple[str, str]:
    """Pastikan model yang dipilih dari UI ada di katalog yang diizinkan dan key-nya tersedia."""
    norm_provider = provider.strip().lower()
    norm_model = model.strip()
    catalog = list_catalog_models()
    match = next(
        (m for m in catalog if m["provider"] == norm_provider and m["model"] == norm_model),
        None,
    )
    if match is None:
        raise ValueError(f"Model '{norm_provider}/{norm_model}' tidak tersedia di katalog Telisik.")
    if not match["available"]:
        raise ValueError(
            f"Provider '{norm_provider}' belum dikonfigurasi (API key belum diisi di server)."
        )
    return norm_provider, norm_model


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
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            max_output_tokens=settings.llm_max_output_tokens,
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
            request_timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            max_tokens=settings.llm_max_output_tokens,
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
            request_timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            max_tokens=settings.llm_max_output_tokens,
            default_headers={
                "HTTP-Referer": settings.resolved_frontend_url,
                "X-Title": "Telisik AI Data Analyst",
            },
        )

    raise ValueError(
        f"Provider LLM '{active_provider}' tidak dikenali. Pilih salah satu: gemini, groq, openrouter."
    )


def extract_message_text(response: Any) -> str:
    """Ekstrak string teks dari berbagai bentuk content LangChain (str atau list of blocks)."""
    content = getattr(response, "content", response)
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                text_val = item.get("text")
                if text_val is not None:
                    parts.append(str(text_val))
        return "\n".join(parts)
    return str(content)
