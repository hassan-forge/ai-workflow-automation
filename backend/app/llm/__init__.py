from app.config import Settings
from app.llm.base import AutomationModel, LeadSignals, TicketTriage


def build_model(settings: Settings) -> AutomationModel:
    if settings.llm_provider == "openai":
        from app.llm.openai_provider import OpenAIModel

        if not settings.openai_api_key:
            raise RuntimeError("LLM_PROVIDER=openai needs OPENAI_API_KEY")
        return OpenAIModel(settings.openai_api_key, settings.openai_model)
    from app.llm.fake_provider import FakeModel

    return FakeModel()


__all__ = ["AutomationModel", "LeadSignals", "TicketTriage", "build_model"]
