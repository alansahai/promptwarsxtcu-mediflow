"""Tests for natural-language Ask MediFlow Q&A endpoint and intent matcher."""

import pytest
from fastapi.testclient import TestClient

from mediflow.data.repository import InMemoryRepository
from mediflow.data.seed import build_seed
from mediflow.domain.clock import FixedClock
from mediflow.domain.exceptions import DomainValidationError
from mediflow.main import create_app
from mediflow.services.ask_intent import (
    detect_intent,
    has_unknown_target,
    match_entity,
    normalize_query,
    parse_query,
)
from mediflow.services.engine import SupplyEngine


def test_ask_intent_parse_query_and_matchers(seeded_engine: SupplyEngine) -> None:
    """Intent parser normalises text, classifies intents, and resolves ID or name entities."""
    facilities = seeded_engine.list_facilities()
    medicines = seeded_engine.list_medicines()

    parsed = parse_query("  Why is FAC-A expiring MED-X?  ", facilities, medicines)
    assert parsed.cleaned_query == "Why is FAC-A expiring MED-X?"
    assert parsed.intent == "expiry"
    assert parsed.facility is not None and parsed.facility.id == "FAC-A"
    assert parsed.medicine is not None and parsed.medicine.id == "MED-X"
    assert parsed.unknown_target is False

    assert detect_intent("Reorder plan for Amoxicillin") == "procurement"
    assert detect_intent("Critical stockout risk tomorrow") == "stockout"
    assert detect_intent("Hello") == "summary"

    named_med = match_entity("Check Paracetamol coverage", medicines, lambda m: (m.id, m.name))
    assert named_med is not None and named_med.id == "MED-PARA"
    assert has_unknown_target("Status of Atlantis Clinic") is True
    assert has_unknown_target("Give me a network summary") is False
    assert normalize_query("  ok  ") == "ok"
    with pytest.raises(DomainValidationError):
        normalize_query("   ")


def test_ask_stockout_intent_matches_facility_and_medicine(client: TestClient) -> None:
    """Stockout query for FAC-A and MED-X returns deterministic Insight structure."""
    res = client.get("/api/v1/ask", params={"q": "Why is FAC-A critical risk for MED-X?"})
    assert res.status_code == 200
    body = res.json()
    assert body["facility_id"] == "FAC-A"
    assert body["medicine_id"] == "MED-X"
    assert body["explanation_source"] == "deterministic"
    assert body["recommended_action"] == "TRANSFER"
    assert "5 usable units cover" in body["explanation"]
    assert f"{body['days_to_stockout']:.1f} days" in body["explanation"]
    assert body["drivers"]


def test_ask_matches_by_facility_and_medicine_name(client: TestClient) -> None:
    """Natural-language names and 'Facility A / Medicine X' aliases resolve accurately."""
    res = client.get(
        "/api/v1/ask", params={"q": "What is the stockout risk at Riverside for Paracetamol?"}
    )
    assert res.status_code == 200
    body = res.json()
    assert body["facility_id"] == "FAC-A"
    assert body["medicine_id"] == "MED-PARA"
    assert body["explanation_source"] == "deterministic"

    alias = client.get("/api/v1/ask", params={"q": "Will Facility A run out of Medicine X?"})
    assert alias.status_code == 200
    alias_body = alias.json()
    assert alias_body["facility_id"] == "FAC-A"
    assert alias_body["medicine_id"] == "MED-X"
    assert alias_body["recommended_action"] == "TRANSFER"
    assert "5 usable units cover" in alias_body["explanation"]


def test_ask_expiry_intent_reports_fefo_at_risk_batches(client: TestClient) -> None:
    """Expiry intent for FAC-B MED-X summarizes at-risk FEFO batch quantities."""
    res = client.get("/api/v1/ask", params={"q": "What batches are expiring at FAC-B for MED-X?"})
    assert res.status_code == 200
    body = res.json()
    assert body["facility_id"] == "FAC-B"
    assert body["medicine_id"] == "MED-X"
    assert body["explanation_source"] == "deterministic"
    assert "at-risk expiry units" in body["explanation"]

    none_risk = client.get("/api/v1/ask", params={"q": "Any expiry risk at FAC-A for MED-X?"})
    assert none_risk.status_code == 200
    assert "No batches have at-risk expiry quantities" in none_risk.json()["explanation"]


def test_ask_procurement_intent_reports_order_plan(client: TestClient) -> None:
    """Procurement query summarizes order quantity and reorder point."""
    res = client.get("/api/v1/ask", params={"q": "What should we procure or reorder for MED-Z?"})
    assert res.status_code == 200
    body = res.json()
    assert body["medicine_id"] == "MED-Z"
    assert body["explanation_source"] == "deterministic"
    assert "Procurement" in body["explanation"] or "replenishment" in body["explanation"]


def test_ask_summary_intent_network_and_facility(client: TestClient) -> None:
    """Summary intent returns KPIs globally or risk breakdown for a single facility."""
    net = client.get("/api/v1/ask", params={"q": "Give me a network summary"})
    assert net.status_code == 200
    assert "stockouts addressable" in net.json()["explanation"]
    assert net.json()["explanation_source"] == "deterministic"

    fac_only = client.get("/api/v1/ask", params={"q": "Summary status for FAC-A"})
    assert fac_only.status_code == 200
    assert fac_only.json()["facility_id"] == "FAC-A"
    assert "CRITICAL/HIGH risk" in fac_only.json()["explanation"]


@pytest.mark.parametrize(
    "unknown_q",
    ["Status of Atlantis Clinic for Unobtainium", "asdfghjkl qwerty 123"],
)
def test_ask_unknown_entity_returns_helpful_guidance(client: TestClient, unknown_q: str) -> None:
    """Unrecognized entity or gibberish returns catalogue guidance deterministically."""
    res = client.get("/api/v1/ask", params={"q": unknown_q})
    assert res.status_code == 200
    body = res.json()
    assert body["explanation_source"] == "deterministic"
    assert "No facility or medicine" in body["explanation"]
    assert "FAC-A" in body["explanation"]


@pytest.mark.parametrize("bad_query", ["", "   ", "x" * 201])
def test_ask_rejects_empty_whitespace_or_oversized_queries(
    client: TestClient, bad_query: str
) -> None:
    """Empty, whitespace-only, and >200-char queries fail with HTTP 422."""
    res = client.get("/api/v1/ask", params={"q": bad_query})
    assert res.status_code == 422


def test_ask_endpoint_enforces_rate_limit(settings_factory) -> None:
    """GET /api/v1/ask enforces the sliding-window rate limiter."""
    limited_app = create_app(settings=settings_factory(rate_limit_calls=2))
    limited_client = TestClient(limited_app)
    assert limited_client.get("/api/v1/ask", params={"q": "network summary"}).status_code == 200
    assert limited_client.get("/api/v1/ask", params={"q": "network summary"}).status_code == 200
    third = limited_client.get("/api/v1/ask", params={"q": "network summary"})
    assert third.status_code == 429
    assert third.json()["error"]["code"] == "rate_limited"


def test_ask_gemini_rewrite_and_silent_fallback(
    monkeypatch: pytest.MonkeyPatch, clock: FixedClock, settings_factory
) -> None:
    """When GEMINI_API_KEY is set, Ask uses Gemini text or silently falls back to deterministic."""
    repo = InMemoryRepository(build_seed(clock.today()))
    gemini_engine = SupplyEngine(repo, clock, settings_factory(gemini_api_key="test-key"))

    monkeypatch.setattr(
        "mediflow.services.ask.rewrite_with_gemini",
        lambda *_args, **_kwargs: "Polished coordinator answer.",
    )
    ok = gemini_engine.ask("Why is FAC-A critical for MED-X?")
    assert ok.explanation_source == "gemini"
    assert ok.explanation == "Polished coordinator answer."

    monkeypatch.setattr(
        "mediflow.services.ask.rewrite_with_gemini",
        lambda *_args, **_kwargs: None,
    )
    fallback = gemini_engine.ask("Why is FAC-A critical for MED-X?")
    assert fallback.explanation_source == "deterministic"
    assert "5 usable units cover" in fallback.explanation
