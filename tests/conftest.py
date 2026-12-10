import pytest
from copy import deepcopy

from engine import Session

BASE_TIME = "2026-12-10T23:20:00+06:00"


@pytest.fixture
def customer():
    return {
        "id": "C-113",
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 1460,
        "last_active_days": 1,
        "avg_monthly_out": 30000,
        "home_geo": "Dhaka",
    }


@pytest.fixture
def transfer(customer):
    return {
        "session_id": "TEST-SESSION",
        "seq": 2,
        "received_at": BASE_TIME,
        "ts": BASE_TIME,
        "type": "TRANSFER",
        "customer": deepcopy(customer),
        "account_id": "A-113",
        "amount": 15000,
        "rail": "NPSB",
        "device_id": "D-01",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": "X-771",
            "bank": "Eastern Bank",
            "name": "Test Payee",
            "first_seen": None,
        },
        "memo": "test transfer",
    }


@pytest.fixture
def session():
    s = Session("TEST-SESSION")
    s.config = {
        "hold_capacity_per_hour": 5,
        "gap_timeout_ms": 1500,
    }
    s.balances = {
        "A-113": 80000,
        "A-222": 20000,
        "X-771": 0,
    }
    return s


@pytest.fixture
def make_rule():
    def factory(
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
    return factory


@pytest.fixture
def compiled(make_rule):
    def factory(*rules, default=None):
        return {
            "default": default or {
                "decision": "APPROVE",
                "reason": "NONE",
            },
            "rules": list(rules),
        }
    return factory
