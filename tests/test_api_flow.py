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
    with TestClient(main.app) as c:
        yield c


BASE_TIME = "2026-12-10T23:20:00+06:00"


def event(session_id, seq, event_type, **fields):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": event_type,
        "ts": BASE_TIME,
        "received_at": BASE_TIME,
        **fields,
    }


def customer():
    return {
        "id": "C-1",
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 1460,
        "last_active_days": 1,
        "avg_monthly_out": 30000,
        "home_geo": "Dhaka",
    }


def session_start(session_id, balance=10000):
    return event(
        session_id,
        1,
        "SESSION_START",
        config={
            "night_start": BASE_TIME,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {
                    "account_id": "A-1",
                    "customer_id": "C-1",
                    "balance": balance,
                }
            ],
            "rules": {
                "version": "TEST-RULES",
                "default": {
                    "decision": "APPROVE",
                    "reason": "NONE",
                },
                "rules": [],
            },
        },
    )


def test_real_session_start_creates_account(client):
    response = client.post(
        "/decide",
        json=session_start("FLOW-1", 10000),
    )

    assert response.status_code == 200
    assert response.json()["decision"] == "ACK"

    session = engine.SESSIONS["FLOW-1"]
    assert session.next_seq == 2
    assert session.balances == {"A-1": 10000}


def test_salary_credit_increases_balance(client):
    client.post("/decide", json=session_start("FLOW-2", 10000))

    salary = event(
        "FLOW-2",
        2,
        "SALARY_CREDIT",
        customer=customer(),
        account_id="A-1",
        amount=5000,
        source="EMPLOYER",
    )

    response = client.post("/decide", json=salary)

    assert response.status_code == 200
    assert response.json()["decision"] == "APPROVE"
    assert response.json()["balance_after"] == 15000
    assert engine.SESSIONS["FLOW-2"].balances["A-1"] == 15000


def test_approved_transfer_deducts_balance(client):
    client.post("/decide", json=session_start("FLOW-3", 10000))

    transfer = event(
        "FLOW-3",
        2,
        "TRANSFER",
        customer=customer(),
        account_id="A-1",
        amount=2500,
        rail="NPSB",
        device_id="D-1",
        geo="Dhaka",
        counterparty={
            "account_id": "EXTERNAL-1",
            "bank": "Test Bank",
            "name": "Test Payee",
            "first_seen": "2026-12-01",
        },
    )

    response = client.post("/decide", json=transfer)

    assert response.status_code == 200
    assert response.json()["decision"] == "APPROVE"
    assert response.json()["balance_after"] == 7500
    assert engine.SESSIONS["FLOW-3"].balances["A-1"] == 7500


def test_unknown_account_is_rejected(client):
    client.post("/decide", json=session_start("FLOW-4", 10000))

    salary = event(
        "FLOW-4",
        2,
        "SALARY_CREDIT",
        customer=customer(),
        account_id="UNKNOWN-ACCOUNT",
        amount=5000,
        source="EMPLOYER",
    )

    response = client.post("/decide", json=salary)

    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_ACCOUNT"}


def test_sessions_have_independent_balances(client):
    first = client.post(
        "/decide",
        json=session_start("ISOLATION-1", 10000),
    )
    second = client.post(
        "/decide",
        json=session_start("ISOLATION-2", 50000),
    )

    assert first.status_code == 200
    assert second.status_code == 200

    assert engine.SESSIONS["ISOLATION-1"].balances["A-1"] == 10000
    assert engine.SESSIONS["ISOLATION-2"].balances["A-1"] == 50000
