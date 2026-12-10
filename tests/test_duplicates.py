import pytest
import engine
from engine import SESSIONS


@pytest.fixture(autouse=True)
def clean_sessions():
    SESSIONS.clear()
    yield
    SESSIONS.clear()


@pytest.mark.asyncio
async def test_exact_duplicate_delivery_is_idempotent(monkeypatch):
    async def fake_compile_ruleset(_ruleset):
        return {
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [],
        }

    monkeypatch.setattr(engine, "compile_ruleset", fake_compile_ruleset)

    first = {
        "session_id": "DUP-SESSION",
        "seq": 1,
        "received_at": "2026-12-10T22:30:01+06:00",
        "ts": "2026-12-10T22:30:00+06:00",
        "type": "SESSION_START",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {
                    "account_id": "A-1",
                    "customer_id": "C-1",
                    "balance": 10000,
                }
            ],
            "rules": {
                "version": "R-1",
                "default": {
                    "decision": "APPROVE",
                    "reason": "NONE",
                },
                "rules": [],
            },
        },
    }

    first_result = await engine.handle(first)

    # Exact same payload: same sequence and same received_at.
    duplicate = {
        **first,
    }

    duplicate_result = await engine.handle(duplicate)

    assert first_result == duplicate_result
    assert SESSIONS["DUP-SESSION"].next_seq == 2


@pytest.mark.asyncio
async def test_same_sequence_with_changed_payload_is_rejected(monkeypatch):
    async def fake_compile_ruleset(_ruleset):
        return {
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [],
        }

    monkeypatch.setattr(engine, "compile_ruleset", fake_compile_ruleset)

    event = {
        "session_id": "DUP-SESSION",
        "seq": 1,
        "received_at": "2026-12-10T22:30:00+06:00",
        "ts": "2026-12-10T22:30:00+06:00",
        "type": "SESSION_START",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {
                    "account_id": "A-1",
                    "customer_id": "C-1",
                    "balance": 10000,
                }
            ],
            "rules": {
                "version": "R-1",
                "default": {
                    "decision": "APPROVE",
                    "reason": "NONE",
                },
                "rules": [],
            },
        },
    }

    await engine.handle(event)

    changed = {
        **event,
        "config": {
            **event["config"],
            "accounts": [
                {
                    "account_id": "A-1",
                    "customer_id": "C-1",
                    "balance": 9999,
                }
            ],
        },
    }

    result = await engine.handle(changed)

    assert result == (409, {"error": "PAYLOAD_MISMATCH"})
