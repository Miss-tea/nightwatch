import pytest
from fastapi.testclient import TestClient

import main
import engine


BASE_TIME = "2026-12-10T23:20:00+06:00"


@pytest.fixture(autouse=True)
def clean_sessions():
    engine.SESSIONS.clear()
    yield
    engine.SESSIONS.clear()


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        yield c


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


def make_rule(
    rule_id,
    decision="HOLD",
    reason="ACCOUNT_TAKEOVER",
    fact="event.type",
    op="eq",
    value="TRANSFER",
    freeze=False,
    stop=False,
    priority=10,
):
    return {
        "id": rule_id,
        "priority": priority,
        "when": {
            "fact": fact,
            "op": op,
            "value": value,
        },
        "then": {
            "decision": decision,
            "reason": reason,
            "freeze": freeze,
        },
        "stop": stop,
    }


def compiled(*rules, default=None):
    return {
        "default": default or {
            "decision": "APPROVE",
            "reason": "NONE",
        },
        "rules": list(rules),
    }


def session_start(session_id, balance=80000, second_account=True):
    accounts = [
        {
            "account_id": "A-1",
            "customer_id": "C-1",
            "balance": balance,
        }
    ]

    if second_account:
        accounts.append({
            "account_id": "A-2",
            "customer_id": "C-2",
            "balance": 20000,
        })

    return event(
        session_id,
        1,
        "SESSION_START",
        config={
            "night_start": BASE_TIME,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": accounts,
            "rules": {
                "version": "TEST-RULES",
                "rules": [],
            },
        },
    )


def transfer_event(
    session_id,
    seq=2,
    amount=15000,
    rail="NPSB",
    counterparty_id="X-1",
):
    return event(
        session_id,
        seq,
        "TRANSFER",
        customer=customer(),
        account_id="A-1",
        amount=amount,
        rail=rail,
        device_id="D-1",
        geo="Dhaka",
        counterparty={
            "account_id": counterparty_id,
            "bank": "Test Bank",
            "name": "Test Payee",
            "first_seen": None,
        },
    )


def install_compiled_rules(monkeypatch, rules):
    async def fake_compile_ruleset(_ruleset):
        return rules

    monkeypatch.setattr(
        engine,
        "compile_ruleset",
        fake_compile_ruleset,
    )


def start_session(client, session_id, balance=80000):
    response = client.post(
        "/decide",
        json=session_start(session_id, balance),
    )

    assert response.status_code == 200
    assert response.json()["decision"] == "ACK"


@pytest.mark.parametrize(
    "decision, expected_balance, expected_reason",
    [
        ("APPROVE", 65000, "NONE"),
        ("HOLD", 65000, "ACCOUNT_TAKEOVER"),
        ("DECLINE", 80000, "ACCOUNT_TAKEOVER"),
    ],
)
def test_api_applies_real_rule_decisions(
    client,
    monkeypatch,
    decision,
    expected_balance,
    expected_reason,
):
    rule = make_rule(
        "R-DECISION",
        decision=decision,
        reason=expected_reason,
    )

    install_compiled_rules(monkeypatch, compiled(rule))

    start_session(client, "DECISION-SESSION")

    response = client.post(
        "/decide",
        json=transfer_event("DECISION-SESSION"),
    )

    assert response.status_code == 200

    body = response.json()

    assert body["decision"] == decision
    assert body["reason_codes"] == [expected_reason]
    assert body["matched_rules"] == ["R-DECISION"]
    assert body["balance_after"] == expected_balance

    session = engine.SESSIONS["DECISION-SESSION"]
    assert session.balances["A-1"] == expected_balance


def test_api_uses_most_severe_matching_decision(
    client,
    monkeypatch,
):
    hold_rule = make_rule(
        "R-HOLD",
        decision="HOLD",
        reason="ACCOUNT_TAKEOVER",
    )

    decline_rule = make_rule(
        "R-DECLINE",
        decision="DECLINE",
        reason="CARD_TESTING",
    )

    install_compiled_rules(
        monkeypatch,
        compiled(hold_rule, decline_rule),
    )

    start_session(client, "SEVERITY-SESSION")

    response = client.post(
        "/decide",
        json=transfer_event("SEVERITY-SESSION"),
    )

    assert response.status_code == 200

    body = response.json()

    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["CARD_TESTING"]
    assert body["matched_rules"] == [
        "R-HOLD",
        "R-DECLINE",
    ]
    assert body["balance_after"] == 80000


def test_api_rule_can_match_transaction_amount(
    client,
    monkeypatch,
):
    rule = make_rule(
        "R-HIGH-AMOUNT",
        decision="HOLD",
        reason="HIGH_VALUE_TRANSACTION",
        fact="txn.amount_pct_of_monthly_avg",
        op="gte",
        value=50,
    )

    install_compiled_rules(monkeypatch, compiled(rule))

    start_session(client, "AMOUNT-SESSION")

    response = client.post(
        "/decide",
        json=transfer_event(
            "AMOUNT-SESSION",
            amount=15000,
        ),
    )

    assert response.status_code == 200

    body = response.json()

    assert body["decision"] == "HOLD"
    assert body["matched_rules"] == ["R-HIGH-AMOUNT"]
    assert body["facts"]["txn.amount_pct_of_monthly_avg"] == 50


def test_api_decline_with_freeze_blocks_next_transaction(
    client,
    monkeypatch,
):
    rule = make_rule(
        "R-FREEZE",
        decision="DECLINE",
        reason="ACCOUNT_TAKEOVER",
        freeze=True,
    )

    install_compiled_rules(monkeypatch, compiled(rule))

    start_session(client, "FREEZE-API-SESSION")

    first = client.post(
        "/decide",
        json=transfer_event("FREEZE-API-SESSION"),
    )

    assert first.status_code == 200
    assert first.json()["decision"] == "DECLINE"
    assert first.json()["actions"] == [
        {"type": "FREEZE", "account_id": "A-1"}
    ]

    session = engine.SESSIONS["FREEZE-API-SESSION"]

    assert "A-1" in session.frozen
    assert session.balances["A-1"] == 80000

    second = client.post(
        "/decide",
        json=transfer_event(
            "FREEZE-API-SESSION",
            seq=3,
            amount=1000,
        ),
    )

    assert second.status_code == 200
    assert second.json()["decision"] == "DECLINE"
    assert second.json()["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert second.json()["balance_after"] == 80000


def test_api_fraud_verdict_refunds_held_transfer(
    client,
    monkeypatch,
):
    rule = make_rule(
        "R-HOLD",
        decision="HOLD",
        reason="ACCOUNT_TAKEOVER",
    )

    install_compiled_rules(monkeypatch, compiled(rule))

    start_session(client, "FRAUD-VERDICT-SESSION")

    transfer = client.post(
        "/decide",
        json=transfer_event("FRAUD-VERDICT-SESSION"),
    )

    assert transfer.status_code == 200
    assert transfer.json()["decision"] == "HOLD"
    assert transfer.json()["balance_after"] == 65000

    verdict = client.post(
        "/decide",
        json=event(
            "FRAUD-VERDICT-SESSION",
            3,
            "ANALYST_VERDICT",
            ref_seq=2,
            verdict="FRAUD",
        ),
    )

    assert verdict.status_code == 200
    assert verdict.json()["decision"] == "ACK"

    session = engine.SESSIONS["FRAUD-VERDICT-SESSION"]

    assert session.balances["A-1"] == 80000
    assert session.holds[2]["open"] is False
    assert "X-1" in session.fraud_payees


def test_api_legit_verdict_credits_internal_counterparty(
    client,
    monkeypatch,
):
    rule = make_rule(
        "R-HOLD",
        decision="HOLD",
        reason="ACCOUNT_TAKEOVER",
    )

    install_compiled_rules(monkeypatch, compiled(rule))

    start_session(client, "LEGIT-VERDICT-SESSION")

    transfer = client.post(
        "/decide",
        json=transfer_event(
            "LEGIT-VERDICT-SESSION",
            rail="INTERNAL",
            counterparty_id="A-2",
        ),
    )

    assert transfer.status_code == 200
    assert transfer.json()["decision"] == "HOLD"

    verdict = client.post(
        "/decide",
        json=event(
            "LEGIT-VERDICT-SESSION",
            3,
            "ANALYST_VERDICT",
            ref_seq=2,
            verdict="LEGIT",
        ),
    )

    assert verdict.status_code == 200
    assert verdict.json()["decision"] == "ACK"

    session = engine.SESSIONS["LEGIT-VERDICT-SESSION"]

    assert session.balances["A-1"] == 65000
    assert session.balances["A-2"] == 35000
    assert session.holds[2]["open"] is False


@pytest.mark.parametrize(
    "verdict",
    ["INVALID", "fraud", ""],
)
def test_api_rejects_invalid_analyst_verdict(
    client,
    verdict,
):
    start_session(client, "INVALID-VERDICT-SESSION")

    response = client.post(
        "/decide",
        json=event(
            "INVALID-VERDICT-SESSION",
            2,
            "ANALYST_VERDICT",
            ref_seq=1,
            verdict=verdict,
        ),
    )

    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}


def test_api_rejects_null_analyst_verdict(client):
    start_session(client, "NULL-VERDICT-SESSION")

    response = client.post(
        "/decide",
        json=event(
            "NULL-VERDICT-SESSION",
            2,
            "ANALYST_VERDICT",
            ref_seq=1,
            verdict=None,
        ),
    )

    assert response.status_code == 400
    assert response.json() == {"error": "MISSING_FIELD"}



def test_api_rejects_boolean_verdict_reference_sequence(client):
    start_session(client, "INVALID-REF-SESSION")

    response = client.post(
        "/decide",
        json=event(
            "INVALID-REF-SESSION",
            2,
            "ANALYST_VERDICT",
            ref_seq=True,
            verdict="FRAUD",
        ),
    )

    assert response.status_code == 400
    assert response.json() == {"error": "INVALID_FIELD"}
