import asyncio
from rules import RuleEngine
from compiler import compile_ruleset

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "CARD_TXN", "BILL_PAY", "MFS_CASHOUT"}
MONEY = MONEY_IN | MONEY_OUT

SESSIONS = {}   # one object per night, so nights never mix

def err(status, code):
    return status, {"error": code}

def ack():
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

class Session:
    def __init__(self, sid):
        self.sid = sid
        self.config = None
        self.balances = {}
        self.frozen = set()
        self.next_seq = 1
        self.responses = {}
        self.payloads = {}
        self.inflight = {}
        self.skipped = set()
        self.events = {}
        self.history = []
        self.holds = {}
        self.hold_used = {}
        self.fraud_payees = set()
        self.engine = RuleEngine()
        self.cond = asyncio.Condition()
        self.gap = 1.5

def money_body(decision, reasons, matched, actions, balance, facts, why):
    return {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
            "actions": actions, "balance_after": balance, "facts": facts, "explanation": why}

def do_money(s, ev):
    t, acc, amt, seq = ev["type"], ev["account_id"], ev["amount"], ev["seq"]
    bal = s.balances
    if t in MONEY_IN:
        bal[acc] += amt
        return money_body("APPROVE", ["NONE"], [], [], bal[acc], {}, "Incoming money is credited.")
    if acc in s.frozen:
        return money_body("DECLINE", ["ACCOUNT_FROZEN"], [], [], bal[acc], {}, "Account is frozen.")
    if bal[acc] < amt:
        return money_body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], bal[acc], {}, "Insufficient funds.")

    r = s.engine.evaluate(ev, s)
    decision, reasons = r["decision"], r["reasons"]
    hour = ev["ts"][:13]
    cap = s.config["hold_capacity_per_hour"]
    if decision == "HOLD" and s.hold_used.get(hour, 0) >= cap:
        decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
    actions = []
    if decision == "DECLINE" and r["freeze"]:
        actions = [{"type": "FREEZE", "account_id": acc}]
        s.frozen.add(acc)
    internal = t == "TRANSFER" and ev["rail"] == "INTERNAL"
    cp = ev["counterparty"]["account_id"] if internal else None
    if decision == "APPROVE":
        bal[acc] -= amt
        if internal:
            bal[cp] += amt
    elif decision == "HOLD":
        bal[acc] -= amt
        s.hold_used[hour] = s.hold_used.get(hour, 0) + 1
        s.holds[seq] = {"acc": acc, "amt": amt, "cp": cp, "open": True}
    why = f"Decision {decision}; matched rules: {r['matched'] or 'none'}; reasons: {reasons}."
    return money_body(decision, reasons, r["matched"], actions, bal[acc], r["facts"], why)

def do_verdict(s, ev):
    ref, v = ev["ref_seq"], ev["verdict"]
    h = s.holds.get(ref)
    if h and h["open"]:
        h["open"] = False
        if v == "FRAUD":
            s.balances[h["acc"]] += h["amt"]
        elif h["cp"]:
            s.balances[h["cp"]] += h["amt"]
    ref_ev = s.events.get(ref)
    if v == "FRAUD" and ref_ev and ref_ev["type"] == "TRANSFER":
        s.fraud_payees.add(ref_ev["counterparty"]["account_id"])

def process(s, ev, compiled=None):
    t = ev["type"]
    if t == "SESSION_START":
        cfg = ev["config"]
        s.config = cfg
        s.gap = cfg["gap_timeout_ms"] / 1000.0
        s.balances = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        s.engine.load(compiled)
        body = ack()
    elif t == "RULES_UPDATE":
        s.engine.load(compiled)
        body = ack()
    elif t == "ANALYST_VERDICT":
        do_verdict(s, ev)
        body = ack()
    elif t in MONEY:
        body = do_money(s, ev)
    else:
        body = ack()
    s.events[ev["seq"]] = ev
    s.history.append((ev, body.get("decision")))
    return 200, body

async def wait_and_process(s, ev):
    k = ev["seq"]
    compiled = None
    if ev["type"] == "SESSION_START":
        compiled = await compile_ruleset(ev["config"]["rules"])
    elif ev["type"] == "RULES_UPDATE":
        compiled = await compile_ruleset(ev["rules"])
    async with s.cond:
        while s.next_seq < k:
            before = s.next_seq
            try:
                await asyncio.wait_for(s.cond.wait(), timeout=s.gap)
            except asyncio.TimeoutError:
                if s.next_seq == before and s.next_seq not in s.inflight:
                    waiting = [q for q in s.inflight if q > s.next_seq]
                    target = min(waiting) if waiting else k
                    for m in range(s.next_seq, target):
                        s.skipped.add(m)
                    s.next_seq = target
                    s.cond.notify_all()
        if k < s.next_seq:
            return err(409, "STALE_SEQ")
        result = process(s, ev, compiled)
        s.responses[k] = result
        s.payloads[k] = ev
        s.next_seq = k + 1
        s.cond.notify_all()
        return result

async def handle(ev):
    sid, k, t = ev["session_id"], ev["seq"], ev["type"]
    s = SESSIONS.get(sid)
    if s is None:
        if t != "SESSION_START":
            return err(400, "UNKNOWN_SESSION")
        s = Session(sid)
        SESSIONS[sid] = s

    if s.config is not None and "account_id" in ev and t in MONEY:
        if ev["account_id"] not in s.balances:
            return err(400, "UNKNOWN_ACCOUNT")
        if t == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and ev["counterparty"]["account_id"] not in s.balances:
            return err(400, "UNKNOWN_ACCOUNT")

    if k in s.responses:
        if s.payloads[k] == ev:
            return s.responses[k]
        return err(409, "PAYLOAD_MISMATCH")
    if k in s.inflight:
        fut, first = s.inflight[k]
        if first != ev:
            return err(409, "PAYLOAD_MISMATCH")
        return await asyncio.shield(fut)
    if k < s.next_seq:
        return err(409, "STALE_SEQ")

    fut = asyncio.get_running_loop().create_future()
    s.inflight[k] = (fut, ev)
    try:
        result = await wait_and_process(s, ev)
    except Exception as e:
        result = err(500, "INTERNAL")
        print("ERROR", repr(e))
    finally:
        s.inflight.pop(k, None)
    if not fut.done():
        fut.set_result(result)
    return result
