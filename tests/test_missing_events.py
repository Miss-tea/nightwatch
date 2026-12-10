from rules import F, RuleEngine


def add_history(s, *events):
    for event in events:
        s.history.append((event, "ACK"))


def test_missing_fact_key_returns_none(session):
    event = {
        "type": "TRANSFER",
        "ts": "2026-12-10T23:20:00+06:00",
        "amount": 1000,
    }

    assert F["f.out_count_10m"](event, session) is None


def test_outgoing_count_excludes_current_event(session, transfer):
    earlier = {
        **transfer,
        "seq": 1,
        "ts": "2026-12-10T23:15:00+06:00",
        "amount": 1000,
    }
    add_history(session, earlier)

    assert F["f.out_count_10m"](transfer, session) == 1


def test_outgoing_count_uses_inclusive_time_boundary(session, transfer):
    boundary_event = {
        **transfer,
        "seq": 1,
        "ts": "2026-12-10T23:10:00+06:00",
    }
    add_history(session, boundary_event)

    assert F["f.out_count_10m"](transfer, session) == 1


def test_outgoing_sum_includes_current_only_for_inc_fact(session, transfer):
    earlier = {
        **transfer,
        "seq": 1,
        "ts": "2026-12-10T23:15:00+06:00",
        "amount": 2000,
    }
    add_history(session, earlier)

    assert F["f.out_sum_30m"](transfer, session) == 2000
    assert F["f.out_sum_30m_inc"](transfer, session) == 17000


def test_customer_amount_skips_login_without_amount(session, transfer):
    login = {
        "type": "LOGIN",
        "ts": "2026-12-10T23:15:00+06:00",
        "customer": {"id": "C-113"},
        "success": True,
    }
    earlier_transfer = {
        **transfer,
        "seq": 1,
        "ts": "2026-12-10T23:16:00+06:00",
        "amount": 2500,
    }
    add_history(session, login, earlier_transfer)

    assert F["f.cust_amt_60m"](transfer, session) == 2500


def test_device_big_count_uses_device_and_minimum_amount(session, transfer):
    qualifying = {
        **transfer,
        "seq": 1,
        "ts": "2026-12-10T23:15:00+06:00",
        "amount": 10000,
    }
    too_small = {
        **transfer,
        "seq": 3,
        "ts": "2026-12-10T23:16:00+06:00",
        "amount": 9999,
    }
    other_device = {
        **transfer,
        "seq": 4,
        "ts": "2026-12-10T23:17:00+06:00",
        "device_id": "OTHER",
        "amount": 20000,
    }
    add_history(session, qualifying, too_small, other_device)

    assert F["f.dev_big_60m"](transfer, session) == 1


def test_distinct_sender_fact_includes_current_transfer(session, transfer):
    earlier = {
        **transfer,
        "seq": 1,
        "ts": "2026-12-10T23:15:00+06:00",
        "account_id": "A-222",
    }
    add_history(session, earlier)

    assert F["f.cp_senders_30m"](transfer, session) == 2


def test_payers_60m_excludes_current_transfer(session, transfer):
    earlier = {
        **transfer,
        "seq": 1,
        "ts": "2026-12-10T23:15:00+06:00",
        "account_id": "A-222",
    }
    add_history(session, earlier)

    assert F["f.payers_60m"](transfer, session) == 1


def test_minutes_since_sim_swap_returns_whole_minutes(session, transfer):
    swap = {
        "type": "SIM_SWAP",
        "ts": "2026-12-10T23:04:59+06:00",
        "customer": {"id": "C-113"},
    }
    add_history(session, swap)

    assert F["f.mins_since_sim_swap"](transfer, session) == 15


def test_minutes_since_sim_swap_is_none_without_prior_event(session, transfer):
    assert F["f.mins_since_sim_swap"](transfer, session) is None


def test_last_memo_uses_latest_prior_transfer(session, transfer):
    first = {
        **transfer,
        "seq": 1,
        "ts": "2026-12-10T23:10:00+06:00",
        "memo": "first memo",
    }
    second = {
        **transfer,
        "seq": 3,
        "ts": "2026-12-10T23:15:00+06:00",
        "memo": "latest memo",
    }
    add_history(session, first, second)

    assert F["f.last_memo"](transfer, session) == "latest memo"


def test_rule_engine_selects_strictest_decision(session, transfer, make_rule):
    rules = [
        make_rule(
            "R-HOLD",
            decision="HOLD",
            reason="MULE_ACTIVITY",
            priority=10,
        ),
        make_rule(
            "R-APPROVE",
            decision="APPROVE",
            reason="NONE",
            priority=20,
        ),
        make_rule(
            "R-DECLINE",
            decision="DECLINE",
            reason="ACCOUNT_TAKEOVER",
            priority=30,
        ),
    ]

    engine = RuleEngine()
    engine.load({
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": rules,
    })

    result = engine.evaluate(transfer, session)

    assert result["decision"] == "DECLINE"


def test_reason_codes_only_come_from_winning_decision(
    session, transfer, make_rule
):
    rules = [
        make_rule(
            "R-HOLD-1",
            decision="HOLD",
            reason="MULE_ACTIVITY",
            priority=10,
        ),
        make_rule(
            "R-DECLINE-1",
            decision="DECLINE",
            reason="ACCOUNT_TAKEOVER",
            priority=20,
        ),
        make_rule(
            "R-DECLINE-2",
            decision="DECLINE",
            reason="CARD_TESTING",
            priority=30,
        ),
    ]

    engine = RuleEngine()
    engine.load({
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": rules,
    })

    result = engine.evaluate(transfer, session)

    assert result["decision"] == "DECLINE"
    assert result["reasons"] == ["ACCOUNT_TAKEOVER", "CARD_TESTING"]
    assert result["matched"] == [
        "R-HOLD-1",
        "R-DECLINE-1",
        "R-DECLINE-2",
    ]


def test_stop_rule_prevents_later_rules_from_matching(
    session, transfer, make_rule
):
    rules = [
        make_rule(
            "R-FIRST",
            decision="HOLD",
            reason="ACCOUNT_TAKEOVER",
            stop=True,
            priority=10,
        ),
        make_rule(
            "R-SECOND",
            decision="DECLINE",
            reason="CARD_TESTING",
            priority=20,
        ),
    ]

    engine = RuleEngine()
    engine.load({
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": rules,
    })

    result = engine.evaluate(transfer, session)

    assert result["decision"] == "HOLD"
    assert result["matched"] == ["R-FIRST"]
