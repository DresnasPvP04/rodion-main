from app.core.config import Settings
from app.llm.base import LLMClient


def make_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "fake":
        from app.llm.fake import FakeLLM

        return FakeLLM()
    from app.llm.gemini import GeminiClient

    assert settings.gemini_api_key and settings.gemini_model
    return GeminiClient(settings.gemini_api_key.get_secret_value(), settings.gemini_model)
