import pytest

from app.config import settings
from app.services import vision_service


@pytest.fixture(autouse=True)
def _offline_gemini(monkeypatch):
    """Keep every test offline: never use the developer's real GEMINI_API_KEY from .env,
    and reset module-level model-discovery / diagnostics state between tests."""
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(vision_service, "_discovered_models", None)
    monkeypatch.setattr(vision_service, "_last_gemini_error", "")
    monkeypatch.setattr(vision_service, "_last_working_model", None)
    yield
