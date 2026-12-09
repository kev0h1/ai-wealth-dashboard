"""G534: Penny runs on the approved model id (Claude Sonnet 5.5 via OpenRouter)."""
from app.services import penny_agent


def test_penny_model_is_approved_id():
    assert penny_agent._MODEL == "anthropic/claude-sonnet-5.5"
