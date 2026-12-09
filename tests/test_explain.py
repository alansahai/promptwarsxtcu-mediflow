"""Unit tests for deterministic decision explainer and Gemini fallback."""

import io
import json
import urllib.error
from datetime import timedelta

import pytest

from mediflow.config import DEPARTURE_HOUR, transfer_limits
from mediflow.domain.clock import FixedClock
from mediflow.domain.models import (
    Facility,
    FacilityType,
    ItemForecast,
    Medicine,
    ProcurementRecommendation,
    RecommendedAction,
    RiskLevel,
    StockBatch,
    TransferProposal,
    TransferStatus,
    Urgency,
)
from mediflow.services.explain import InsightRequest, build_insight


class _FakeHttpResponse(io.BytesIO):
    """Minimal context-manager HTTP response stub."""

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _sample_inputs(sim_date):
    fac_a = Facility(
        id="FAC-A",
        name="Riverside",
        facility_type=FacilityType.HOSPITAL,
        latitude=17.40,
        longitude=78.50,
        district="Riverside",
    )
    fac_b = Facility(
        id="FAC-B",
        name="Market",
        facility_type=FacilityType.PHARMACY,
        latitude=17.70,
        longitude=78.50,
        district="Market",
    )
    med_x = Medicine(id="MED-X", name="Medicine X", form="unit", unit_value=25.0, lead_time_days=10)
    fc = ItemForecast(
        facility_id="FAC-A",
        medicine_id="MED-X",
        usable_stock=5,
        expired_stock=2,
        average_daily_demand=1.25,
        history_mean=1.25,
        demand_std=0.4,
        trend_per_day=0.05,
        spike_detected=False,
        days_to_stockout=4.0,
        stockout_date=sim_date + timedelta(days=4),
        risk=RiskLevel.CRITICAL,
        confidence=0.88,
        daily_forecast=[1.25] * 30,
    )
    batches = [
        StockBatch(
            id="B-1",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="LOT-1",
            quantity=5,
            expiry_date=sim_date + timedelta(days=120),
        )
    ]
    return fac_a, fac_b, med_x, fc, batches


def test_explainer_deterministic_includes_block_reason_and_projection(
    sim_date, settings_factory
) -> None:
    """Offline explainer works without key and reports transfer block reasons."""
    fac_a, fac_far, med_x, fc, batches = _sample_inputs(sim_date)
    far = fac_far.model_copy(update={"latitude": 23.0, "longitude": 85.0})
    fc_far = fc.model_copy(
        update={"facility_id": "FAC-B", "usable_stock": 200, "risk": RiskLevel.LOW}
    )
    insight = build_insight(
        InsightRequest(
            facility=fac_a,
            medicine=med_x,
            forecast=fc,
            all_forecasts={("FAC-A", "MED-X"): fc, ("FAC-B", "MED-X"): fc_far},
            facilities=[fac_a, far],
            batches=batches,
            proposals=[],
            procurement=None,
            as_of=sim_date,
            limits=transfer_limits(),
            settings=settings_factory(gemini_api_key=None),
        )
    )
    assert insight.explanation_source == "deterministic"
    assert insight.recommended_action == RecommendedAction.PROCURE
    assert insight.block_reason is not None and "150 km" in insight.block_reason
    assert len(insight.projection) == 31
    assert "4.0 days" in insight.explanation
    assert any("Expired stock excluded" in d for d in insight.drivers)
    assert any("upward trend" in d for d in insight.drivers)


def test_explainer_covers_transfer_only_and_both_and_monitor_paths(
    sim_date, settings_factory
) -> None:
    """Action recommendation accurately picks TRANSFER, BOTH, and MONITOR."""
    fac_a, fac_b, med_x, fc, batches = _sample_inputs(sim_date)
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    prop = TransferProposal(
        id="PROP-X-B-A-1-1",
        medicine_id="MED-X",
        donor_facility_id="FAC-B",
        receiver_facility_id="FAC-A",
        batch_id="B-B-1",
        batch_number="LOT-B-1",
        quantity=13,
        distance_km=33.0,
        transit_hours=1.5,
        arrival_date=sim_date,
        expiry_date=sim_date + timedelta(days=45),
        score=88.0,
        status=TransferStatus.PENDING_APPROVAL,
        rationale="Transfer",
        pair_key="k",
        created_at=clock.now(),
    )
    proc = ProcurementRecommendation(
        facility_id="FAC-A",
        medicine_id="MED-X",
        average_daily_demand=1.25,
        demand_std=0.4,
        lead_time_days=10,
        safety_stock=2.1,
        reorder_point=14.6,
        order_up_to=37.1,
        usable_stock=5,
        inbound_transfers=13,
        inbound_orders=0,
        outbound_transfers=0,
        net_position=18.0,
        order_quantity=20,
        order_by=sim_date + timedelta(days=2),
        urgency=Urgency.SOON,
        reason="Need order",
    )

    transfer_only = build_insight(
        InsightRequest(
            fac_a,
            med_x,
            fc.model_copy(update={"spike_detected": True}),
            {
                ("FAC-A", "MED-X"): fc,
                ("FAC-B", "MED-X"): fc.model_copy(update={"facility_id": "FAC-B"}),
            },
            [fac_a, fac_b],
            batches,
            [prop],
            None,
            sim_date,
            transfer_limits(),
            settings_factory(gemini_api_key=None),
        )
    )
    assert transfer_only.recommended_action == RecommendedAction.TRANSFER
    assert "Demand spike detected" in " ".join(transfer_only.drivers)

    emergency_insight = build_insight(
        InsightRequest(
            fac_a,
            med_x,
            fc.model_copy(update={"usable_stock": 0, "days_to_stockout": 0.0}),
            {("FAC-A", "MED-X"): fc},
            [fac_a, fac_b],
            [],
            [prop.model_copy(update={"is_emergency": True})],
            None,
            sim_date,
            transfer_limits(),
            settings_factory(gemini_api_key=None),
        )
    )
    assert "emergency same-day" in emergency_insight.explanation.lower()
    assert any("Emergency same-day" in d for d in emergency_insight.drivers)

    both = build_insight(
        InsightRequest(
            fac_a,
            med_x,
            fc,
            {("FAC-A", "MED-X"): fc},
            [fac_a, fac_b],
            batches,
            [prop],
            proc,
            sim_date,
            transfer_limits(),
            settings_factory(gemini_api_key=None),
        )
    )
    assert both.recommended_action == RecommendedAction.BOTH
    assert "BOTH" in both.explanation

    zero_fc = fc.model_copy(
        update={
            "average_daily_demand": 0.0,
            "days_to_stockout": None,
            "stockout_date": None,
            "risk": RiskLevel.LOW,
        }
    )
    monitor = build_insight(
        InsightRequest(
            fac_a,
            med_x,
            zero_fc,
            {("FAC-A", "MED-X"): zero_fc},
            [fac_a],
            batches,
            [],
            None,
            sim_date,
            transfer_limits(),
            settings_factory(gemini_api_key=None),
        )
    )
    assert monitor.recommended_action == RecommendedAction.MONITOR
    assert "negligible demand" in monitor.explanation


def test_explainer_uses_gemini_when_configured_and_succeeds(
    monkeypatch, sim_date, settings_factory
) -> None:
    """When GEMINI_API_KEY is set and Gemini responds cleanly, use rewritten text."""
    fac_a, _, med_x, fc, batches = _sample_inputs(sim_date)
    payload = json.dumps(
        {
            "candidates": [
                {"content": {"parts": [{"text": "Natural explanation from Gemini for FAC-A."}]}}
            ]
        }
    ).encode("utf-8")

    def fake_urlopen(_req, timeout=0):
        _ = timeout
        return _FakeHttpResponse(payload)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    insight = build_insight(
        InsightRequest(
            fac_a,
            med_x,
            fc,
            {("FAC-A", "MED-X"): fc},
            [fac_a],
            batches,
            [],
            None,
            sim_date,
            transfer_limits(),
            settings_factory(gemini_api_key="test-key-not-real"),
        )
    )
    assert insight.explanation_source == "gemini"
    assert "Natural explanation from Gemini" in insight.explanation


def test_explainer_falls_back_silently_on_gemini_error_or_oversized_text(
    monkeypatch, sim_date, settings_factory
) -> None:
    """Network failures or oversized responses from Gemini fall back silently."""
    fac_a, _, med_x, fc, batches = _sample_inputs(sim_date)

    def broken_urlopen(_req, timeout=0):
        _ = timeout
        raise urllib.error.URLError("offline")

    monkeypatch.setattr("urllib.request.urlopen", broken_urlopen)
    req = InsightRequest(
        fac_a,
        med_x,
        fc,
        {("FAC-A", "MED-X"): fc},
        [fac_a],
        batches,
        [],
        None,
        sim_date,
        transfer_limits(),
        settings_factory(gemini_api_key="test-key-not-real"),
    )
    insight = build_insight(req)
    assert insight.explanation_source == "deterministic"
    assert "FAC-A" in insight.explanation

    oversized = json.dumps({"candidates": [{"content": {"parts": [{"text": "x" * 2500}]}}]}).encode(
        "utf-8"
    )
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda _r, timeout=0: _FakeHttpResponse(oversized)
    )
    insight_2 = build_insight(req)
    assert insight_2.explanation_source == "deterministic"


@pytest.mark.parametrize(
    "raw_body",
    [
        b"not-valid-json",
        b"{}",
        b'{"candidates": []}',
        b'{"candidates": [{"content": {"parts": [{"text": "   "}]}}]}',
    ],
)
def test_explainer_falls_back_on_malformed_or_empty_gemini_json(
    monkeypatch, sim_date, settings_factory, raw_body: bytes
) -> None:
    """Malformed JSON or empty Gemini candidate blocks silently fall back."""
    fac_a, _, med_x, fc, batches = _sample_inputs(sim_date)
    monkeypatch.setattr("urllib.request.urlopen", lambda _r, timeout=0: _FakeHttpResponse(raw_body))
    insight = build_insight(
        InsightRequest(
            fac_a,
            med_x,
            fc,
            {("FAC-A", "MED-X"): fc},
            [fac_a],
            batches,
            [],
            None,
            sim_date,
            transfer_limits(),
            settings_factory(gemini_api_key="test-key-not-real"),
        )
    )
    assert insight.explanation_source == "deterministic"
    assert "FAC-A" in insight.explanation


def test_explain_surfaces_cold_chain_block_reason(sim_date, settings_factory) -> None:
    """Missing 2-8C capability at receiver or donor surfaces a clear cold-chain block reason."""
    fac_a, fac_b, _, fc, batches = _sample_inputs(sim_date)
    cold_med = Medicine(
        id="MED-INSU",
        name="Soluble insulin 100 IU/ml",
        form="vial",
        unit_value=120.0,
        lead_time_days=14,
        cold_chain_required=True,
    )
    cold_fc = fc.model_copy(update={"medicine_id": "MED-INSU"})
    peer_fc = fc.model_copy(
        update={
            "facility_id": "FAC-B",
            "medicine_id": "MED-INSU",
            "usable_stock": 80,
            "average_daily_demand": 0.5,
            "days_to_stockout": 160.0,
            "risk": RiskLevel.LOW,
        }
    )

    nocold_rx = fac_a.model_copy(update={"cold_chain_capable": False})
    rx_insight = build_insight(
        InsightRequest(
            nocold_rx,
            cold_med,
            cold_fc,
            {("FAC-A", "MED-INSU"): cold_fc, ("FAC-B", "MED-INSU"): peer_fc},
            [nocold_rx, fac_b],
            batches,
            [],
            None,
            sim_date,
            transfer_limits(),
            settings_factory(),
        )
    )
    assert rx_insight.block_reason is not None
    assert "2-8C cold-chain storage" in rx_insight.block_reason
    assert nocold_rx.id in rx_insight.block_reason

    nocold_donor = fac_b.model_copy(update={"cold_chain_capable": False})
    tx_insight = build_insight(
        InsightRequest(
            fac_a,
            cold_med,
            cold_fc,
            {("FAC-A", "MED-INSU"): cold_fc, ("FAC-B", "MED-INSU"): peer_fc},
            [fac_a, nocold_donor],
            batches,
            [],
            None,
            sim_date,
            transfer_limits(),
            settings_factory(),
        )
    )
    assert tx_insight.block_reason is not None
    assert "2-8C cold-chain capability" in tx_insight.block_reason
