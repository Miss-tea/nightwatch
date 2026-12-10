from engine import process


def test_decline_with_freeze_freezes_account(
    session, transfer, compiled, make_rule
):
    decline_rule = make_rule(
        "R-FREEZE",
        decision="DECLINE",
        reason="ACCOUNT_TAKEOVER",
        freeze=True,
    )

    session.engine.load(compiled(decline_rule))

    status, body = process(
        session,
        transfer,
        compiled(decline_rule),
    )

    assert status == 200
    assert body["decision"] == "DECLINE"
    assert body["actions"] == [
        {"type": "FREEZE", "account_id": "A-113"}
    ]
    assert "A-113" in session.frozen
    assert session.balances["A-113"] == 80000


def test_frozen_account_cannot_make_another_outgoing_payment(
    session, transfer, compiled, make_rule
):
    decline_rule = make_rule(
        "R-FREEZE",
        decision="DECLINE",
        reason="ACCOUNT_TAKEOVER",
        freeze=True,
    )

    session.engine.load(compiled(decline_rule))
    process(session, transfer, compiled(decline_rule))

    next_transfer = {
        **transfer,
        "seq": 3,
        "ts": "2026-12-10T23:25:00+06:00",
        "received_at": "2026-12-10T23:25:00+06:00",
        "amount": 1000,
    }

    status, body = process(
        session,
        next_transfer,
        compiled(),
    )

    assert status == 200
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert body["balance_after"] == 80000


def test_decline_without_freeze_does_not_freeze_account(
    session, transfer, compiled, make_rule
):
    decline_rule = make_rule(
        "R-DECLINE",
        decision="DECLINE",
        reason="CARD_TESTING",
        freeze=False,
    )

    session.engine.load(compiled(decline_rule))

    _, body = process(
        session,
        transfer,
        compiled(decline_rule),
    )

    assert body["decision"] == "DECLINE"
    assert session.frozen == set()


def test_insufficient_funds_declines_without_running_rule(
    session, transfer, compiled, make_rule
):
    session.balances["A-113"] = 100

    decline_rule = make_rule(
        "R-FREEZE",
        decision="DECLINE",
        reason="ACCOUNT_TAKEOVER",
        freeze=True,
    )

    session.engine.load(compiled(decline_rule))

    _, body = process(
        session,
        transfer,
        compiled(decline_rule),
    )

    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert body["matched_rules"] == []
    assert session.frozen == set()
