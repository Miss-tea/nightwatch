from engine import process, do_verdict


def test_hold_deducts_balance_and_creates_open_hold(
    session, transfer, compiled, make_rule
):
    hold_rule = make_rule(
        "R-HOLD",
        decision="HOLD",
        reason="ACCOUNT_TAKEOVER",
    )

    session.engine.load(compiled(hold_rule))

    status, body = process(
        session,
        transfer,
        compiled(hold_rule),
    )

    assert status == 200
    assert body["decision"] == "HOLD"
    assert body["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert body["balance_after"] == 65000
    assert session.holds[transfer["seq"]] == {
        "acc": "A-113",
        "amt": 15000,
        "cp": None,
        "open": True,
    }


def test_fraud_verdict_refunds_sender_and_marks_payee(
    session, transfer, compiled, make_rule
):
    hold_rule = make_rule("R-HOLD", decision="HOLD")

    session.engine.load(compiled(hold_rule))
    process(session, transfer, compiled(hold_rule))

    verdict = {
        "type": "ANALYST_VERDICT",
        "seq": 3,
        "ref_seq": 2,
        "verdict": "FRAUD",
    }

    do_verdict(session, verdict)

    assert session.balances["A-113"] == 80000
    assert session.holds[2]["open"] is False
    assert "X-771" in session.fraud_payees


def test_legit_verdict_credits_internal_counterparty(
    session, transfer, compiled, make_rule
):
    internal_transfer = {
        **transfer,
        "rail": "INTERNAL",
        "counterparty": {
            **transfer["counterparty"],
            "account_id": "A-222",
        },
    }

    hold_rule = make_rule("R-HOLD", decision="HOLD")

    session.engine.load(compiled(hold_rule))
    process(session, internal_transfer, compiled(hold_rule))

    verdict = {
        "type": "ANALYST_VERDICT",
        "seq": 3,
        "ref_seq": 2,
        "verdict": "LEGIT",
    }

    do_verdict(session, verdict)

    assert session.balances["A-113"] == 65000
    assert session.balances["A-222"] == 35000
    assert session.holds[2]["open"] is False


def test_verdict_does_not_process_same_hold_twice(
    session, transfer, compiled, make_rule
):
    hold_rule = make_rule("R-HOLD", decision="HOLD")

    session.engine.load(compiled(hold_rule))
    process(session, transfer, compiled(hold_rule))

    verdict = {
        "type": "ANALYST_VERDICT",
        "seq": 3,
        "ref_seq": 2,
        "verdict": "FRAUD",
    }

    do_verdict(session, verdict)
    do_verdict(session, verdict)

    assert session.balances["A-113"] == 80000
    assert session.holds[2]["open"] is False
