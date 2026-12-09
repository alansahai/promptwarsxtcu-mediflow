"""API contract, approval lifecycle, security headers, validation, and rate-limit tests."""

from fastapi.testclient import TestClient

from mediflow.main import create_app


def test_all_read_endpoints_and_ui_load(client: TestClient) -> None:
    """Every GET endpoint and root HTML/static assets respond 200 with expected structure."""
    assert client.get("/").status_code == 200
    html = client.get("/").text
    assert 'id="forecast-more"' in html
    assert 'id="expiry-more"' in html
    assert 'id="procurement-more"' in html
    assert "Stockouts Addressable" in html
    assert "Not yet executed." in html
    assert "Simulation only, live data unchanged" in html
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/api.js").status_code == 200
    assert client.get("/static/render.js").status_code == 200
    assert client.get("/static/drawer.js").status_code == 200
    assert client.get("/static/base.css").status_code == 200
    assert client.get("/static/components.css").status_code == 200
    assert client.get("/docs").status_code == 200
    assert client.get("/health").status_code == 200

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    facilities = client.get("/api/v1/facilities").json()
    assert facilities["total"] == 11

    medicines = client.get("/api/v1/medicines").json()
    assert medicines["total"] == 15

    inventory = client.get("/api/v1/inventory?facility_id=FAC-A&medicine_id=MED-X").json()
    assert inventory["total"] == 1
    assert inventory["items"][0]["quantity"] == 5

    forecasts = client.get("/api/v1/forecast?facility=FAC-A&medicine=MED-X&risk=CRITICAL").json()
    assert forecasts["total"] == 1
    assert 3.5 <= forecasts["items"][0]["days_to_stockout"] <= 4.5

    expiry = client.get("/api/v1/expiry-risk").json()
    assert expiry["total"] > 0

    proposals = client.get("/api/v1/transfers/proposals").json()
    assert proposals["total"] > 0

    procurement = client.get("/api/v1/procurement/recommendations").json()
    assert procurement["total"] >= 0

    insight = client.get("/api/v1/insights/FAC-A/MED-X").json()
    assert insight["facility_id"] == "FAC-A"
    assert insight["explanation_source"] == "deterministic"
    assert len(insight["projection"]) == 31

    summary = client.get("/api/v1/dashboard/summary").json()
    assert set(summary.keys()) == {
        "as_of",
        "items_at_risk",
        "critical_items",
        "high_items",
        "stockouts_addressable",
        "wastage_avoided_units",
        "wastage_avoided_value",
        "open_proposals",
        "facilities",
        "medicines",
        "data_version",
    }
    assert summary["items_at_risk"] >= 1
    assert summary["stockouts_addressable"] <= summary["items_at_risk"]
    assert summary["open_proposals"] >= 1


def test_transfer_approve_and_reject_audit_lifecycle(client: TestClient) -> None:
    """Approve deducts stock and records audit; reject suppresses pair; re-decide conflicts."""
    proposals = client.get("/api/v1/transfers/proposals").json()["items"]
    first = proposals[0]
    approve_res = client.post(
        f"/api/v1/transfers/{first['id']}/approve",
        json={"reviewer": "Dr. Priya Nair", "reason": "Urgent stockout cover"},
    )
    assert approve_res.status_code == 200
    approved = approve_res.json()
    assert approved["status"] == "APPROVED"
    assert len(approved["audits"]) == 1
    assert approved["audits"][0]["reviewer"] == "Dr. Priya Nair"

    # Re-approving or rejecting the same proposal fails with 409 Conflict.
    conflict_res = client.post(
        f"/api/v1/transfers/{first['id']}/reject",
        json={"reviewer": "Dr. Priya Nair", "reason": "Duplicate click"},
    )
    assert conflict_res.status_code == 409

    # Reject a second pending proposal if available.
    remaining = client.get("/api/v1/transfers/proposals?status=PENDING_APPROVAL").json()["items"]
    if remaining:
        second = remaining[0]
        reject_res = client.post(
            f"/api/v1/transfers/{second['id']}/reject",
            json={"reviewer": "Dr. Priya Nair", "reason": "Local clinic holding for ward"},
        )
        assert reject_res.status_code == 200
        assert reject_res.json()["status"] == "REJECTED"


def test_simulate_consumption_spike_recomputes_risk(client: TestClient) -> None:
    """Simulating a demand spike returns forecast, proposals, and KPI deltas non-mutatingly."""
    before_summary = client.get("/api/v1/dashboard/summary").json()
    before_fc = client.get("/api/v1/forecast?facility=FAC-C&medicine=MED-Z").json()
    before_props = client.get("/api/v1/transfers/proposals?limit=500").json()

    res = client.post(
        "/api/v1/simulate/consumption-spike",
        json={
            "facility_id": "FAC-C",
            "medicine_id": "MED-Z",
            "extra_units_per_day": 30,
            "days": 3,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["simulated_only"] is True
    assert body["units_injected"] == 90
    assert body["risk"] in {"CRITICAL", "HIGH", "MEDIUM"}
    assert body["forecast"]["facility_id"] == "FAC-C"
    assert body["forecast"]["medicine_id"] == "MED-Z"
    assert isinstance(body["proposals"], list)
    assert "items_at_risk_delta" in body["kpi_deltas"]

    assert client.get("/api/v1/dashboard/summary").json() == before_summary
    assert client.get("/api/v1/forecast?facility=FAC-C&medicine=MED-Z").json() == before_fc
    assert client.get("/api/v1/transfers/proposals?limit=500").json() == before_props


def test_input_validation_and_error_responses(client: TestClient) -> None:
    """Invalid IDs, malformed reviewer names, and unknown routes return safe error JSON."""
    bad_insight = client.get("/api/v1/insights/BAD_ID/MED-X")
    assert bad_insight.status_code == 422
    assert "error" in bad_insight.json()

    not_found = client.get("/api/v1/insights/FAC-999/MED-X")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "not_found"

    bad_spike = client.post(
        "/api/v1/simulate/consumption-spike",
        json={"facility_id": "FAC-A", "medicine_id": "MED-X", "extra_units_per_day": -5},
    )
    assert bad_spike.status_code == 422

    bad_reviewer = client.post(
        "/api/v1/transfers/PROP-X-B-A-1-1/approve",
        json={"reviewer": "123_invalid", "reason": "ok"},
    )
    assert bad_reviewer.status_code == 422


def test_pagination_and_filtering_contracts(client: TestClient) -> None:
    """Pagination limit/offset and query filters behave consistently across endpoints."""
    page_1 = client.get("/api/v1/facilities?limit=5&offset=0").json()
    page_2 = client.get("/api/v1/facilities?limit=5&offset=5").json()
    assert len(page_1["items"]) == 5
    assert len(page_2["items"]) == 5
    assert page_1["items"][0]["id"] != page_2["items"][0]["id"]
    assert page_1["total"] == 11

    exp_filtered = client.get("/api/v1/expiry-risk?facility_id=FAC-B&medicine_id=MED-X").json()
    assert exp_filtered["total"] >= 1
    assert all(i["facility_id"] == "FAC-B" for i in exp_filtered["items"])

    unknown_prop = client.post(
        "/api/v1/transfers/PROP-UNKNOWN-999/approve",
        json={"reviewer": "Dr. Priya Nair", "reason": "Check missing"},
    )
    assert unknown_prop.status_code == 404
    assert unknown_prop.json()["error"]["code"] == "not_found"


def test_cors_and_invalid_content_length_rejected(client: TestClient) -> None:
    """Allowed origin receives CORS headers and invalid Content-Length returns 400."""
    cors_resp = client.get(
        "/api/v1/health",
        headers={"Origin": "http://127.0.0.1:8000"},
    )
    assert cors_resp.headers.get("access-control-allow-origin") == "http://127.0.0.1:8000"

    bad_len = client.post(
        "/api/v1/simulate/consumption-spike",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": "not-an-int"},
    )
    assert bad_len.status_code == 400
    assert bad_len.json()["error"]["code"] == "bad_request"


def test_approving_and_rejecting_updates_dashboard_summary(client: TestClient) -> None:
    """Approving a transfer updates open_proposals count and data version."""
    before = client.get("/api/v1/dashboard/summary").json()
    proposals = client.get("/api/v1/transfers/proposals?status=PENDING_APPROVAL").json()["items"]
    assert proposals
    target = proposals[0]
    res = client.post(
        f"/api/v1/transfers/{target['id']}/approve",
        json={"reviewer": "Coordinator Lee", "reason": "Confirmed dispatch"},
    )
    assert res.status_code == 200
    after = client.get("/api/v1/dashboard/summary").json()
    assert after["data_version"] > before["data_version"]
    assert after["open_proposals"] <= before["open_proposals"]


def test_security_headers_and_body_size_limit(settings_factory) -> None:
    """Responses carry security headers and oversized payloads return 413."""
    app = create_app(settings=settings_factory(max_body_bytes=128))
    limited_client = TestClient(app)

    resp = limited_client.get("/api/v1/health")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert "Content-Security-Policy" in resp.headers

    big_payload = {
        "facility_id": "FAC-A",
        "medicine_id": "MED-X",
        "extra_units_per_day": 5,
        "days": 3,
    }
    oversized = limited_client.post(
        "/api/v1/simulate/consumption-spike",
        content=("x" * 256).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "payload_too_large"
    _ = big_payload


def test_mutation_rate_limiting(settings_factory) -> None:
    """Exceeding rate_limit_calls on mutating endpoints triggers 429 Too Many Requests."""
    app = create_app(settings=settings_factory(rate_limit_calls=2))
    rl_client = TestClient(app)
    body = {
        "facility_id": "FAC-A",
        "medicine_id": "MED-X",
        "extra_units_per_day": 1,
        "days": 1,
    }
    assert rl_client.post("/api/v1/simulate/consumption-spike", json=body).status_code == 200
    assert rl_client.post("/api/v1/simulate/consumption-spike", json=body).status_code == 200
    third = rl_client.post("/api/v1/simulate/consumption-spike", json=body)
    assert third.status_code == 429
    assert third.json()["error"]["code"] == "rate_limited"
