import pytest
from fastapi.testclient import TestClient

import main
import engine


@pytest.fixture(autouse=True)
def clean_sessions():
    engine.SESSIONS.clear()
    yield
    engine.SESSIONS.clear()


@pytest.fixture
def client():
    with TestClient(main.app) as test_client:
        yield test_client


def base_event(**overrides):
    event = {
        "session_id": "API-TEST-SESSION",
        "seq": 1,
        "type": "SESSION_END",
        "ts": "2026-12-10T23:20:00+06:00",
        "received_at": "2026-12-10T23:20:01+06:00",
    }
    event.update(overrides)
    return event


def test_health_endpoint_returns_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_malformed_json_returns_400(client):
    response = client.post(
        "/decide",
        content='{"session_id": "broken"',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"error": "MALFORMED_JSON"}


@pytest.mark.parametrize("payload", [
    "[]",
    '"not an object"',
    "123",
    "null",
])
def test_non_object_json_returns_400(client, payload):
    response = client.post(
        "/decide",
        content=payload,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"error": "MALFORMED_JSON"}


def test_missing_required_field_returns_400(client):
    event = base_event()
    del event["session_id"]

    response = client.post("/decide", json=event)

    assert response.status_code == 400
    assert response.json() == {"error": "MISSING_FIELD"}


def test_invalid_sequence_type_returns_400(client):
    event = base_event(seq=True)

    response = client.post("/decide", json=event)

    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}


def test_valid_event_passes_engine_response_through(client, monkeypatch):
    expected_body = {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }
    received_events = []

    async def fake_handle(event):
        received_events.append(event)
        return 202, expected_body

    monkeypatch.setattr(main, "handle", fake_handle)

    event = base_event()

    response = client.post("/decide", json=event)

    assert response.status_code == 202
    assert response.json() == expected_body
    assert received_events == [event]


def test_unknown_session_returns_400_from_engine(client):
    event = base_event()

    response = client.post("/decide", json=event)

    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_SESSION"}
