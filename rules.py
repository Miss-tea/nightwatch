import unicodedata
from functools import lru_cache
from datetime import datetime, date

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
MONEY_OUT = set(OUT)
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


@lru_cache(maxsize=200000)
def pts(s):
    return datetime.fromisoformat(s).timestamp()

def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)

def sub(d, *path):
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    return d

# ---- keys: what a past event must share with the current one ----
def K_acc(e):  return e.get("account_id")
def K_cust(e): return sub(e, "customer", "id")
def K_card(e): return e.get("card_id")
def K_dev(e):  return e.get("device_id")
def K_cp(e):   return sub(e, "counterparty", "account_id")

FAILED = lambda e: e.get("success") is False
OK_LOGIN = lambda e: e.get("success") is True


def sel(s, ev, types, key, W, cur=False, flt=None):
    k = key(ev)
    if k is None:
        return None                      # current event has no value at the key -> missing
    t = pts(ev["ts"])
    lo = t - W * 60
    res = []
    for e, _ in s.history:
        if e["type"] in types and key(e) == k and lo <= pts(e["ts"]) <= t and (flt is None or flt(e)):
            res.append(e)
    if cur and ev["type"] in types and (flt is None or flt(ev)):
        res.append(ev)
    return res

def mk_count(types, key, W, cur=False, flt=None):
    def f(ev, s):
        L = sel(s, ev, types, key, W, cur, flt)
        return None if L is None else len(L)
    return f

def mk_sum(types, key, W, cur=False, flt=None):
    def f(ev, s):
        L = sel(s, ev, types, key, W, cur, flt)
        return None if L is None else sum(e["amount"] for e in L if is_int(e.get("amount")))
    return f

def mk_max(types, key, W, cur=False, flt=None):
    def f(ev, s):
        L = sel(s, ev, types, key, W, cur, flt)
        if L is None:
            return None
        a = [e["amount"] for e in L if is_int(e.get("amount"))]
        return max(a) if a else None
    return f

def mk_distinct(types, key, W, field, cur=False, flt=None):
    def f(ev, s):
        L = sel(s, ev, types, key, W, cur, flt)
        if L is None:
            return None
        return len({(type(v).__name__, v) for e in L for v in [field(e)] if v is not None})
    return f

def mk_since(types, key, flt=None):
    def f(ev, s):
        k = key(ev)
        if k is None:
            return None
        for e, _ in reversed(s.history):
            if e["type"] in types and key(e) == k and (flt is None or flt(e)):
                return int((pts(ev["ts"]) - pts(e["ts"])) // 60)
        return None
    return f

def mk_last(types, key, field):
    def f(ev, s):
        k = key(ev)
        if k is None:
            return None
        for e, _ in reversed(s.history):
            if e["type"] in types and key(e) == k:
                return field(e)          # latest event decides, even if its field is absent
        return None
    return f

F = {}
for n in (10, 15, 20, 25, 30):
    F[f"f.out_count_{n}m"] = mk_count(OUT, K_acc, n)
F["f.out_cnt_60m"] = mk_count(OUT, K_acc, 60)
for n in (15, 30, 60, 90):
    F[f"f.out_sum_{n}m"] = mk_sum(OUT, K_acc, n)
F["f.out_sum_30m_inc"] = mk_sum(OUT, K_acc, 30, cur=True)
F["f.out_new_sum_90m"] = mk_sum(("TRANSFER",), K_acc, 90,
                                flt=lambda e: sub(e, "counterparty", "first_seen") is None)
F["f.mins_since_out"] = mk_since(OUT, K_acc)
F["f.tr_max_60m"] = mk_max(("TRANSFER",), K_acc, 60)
F["f.cashouts_10m"] = mk_count(("MFS_CASHOUT",), K_acc, 10)
F["f.cash_count_60m"] = mk_count(("MFS_CASHOUT",), K_cust, 60)
F["f.cash_max_45m"] = mk_max(("MFS_CASHOUT",), K_acc, 45)
F["f.agents_90m"] = mk_distinct(("MFS_CASHOUT",), K_acc, 90, lambda e: e.get("agent_id"), cur=True)
F["f.bills_20m"] = mk_count(("BILL_PAY",), K_acc, 20)
F["f.card_cnt_5m"] = mk_count(("CARD_TXN",), K_card, 5)
F["f.card_count_10m"] = mk_count(("CARD_TXN",), K_card, 10)
F["f.card_txn_15m"] = mk_count(("CARD_TXN",), K_card, 15)
F["f.card_30m"] = mk_count(("CARD_TXN",), K_card, 30)
F["f.small_card_10m"] = mk_count(("CARD_TXN",), K_card, 10,
                                 flt=lambda e: is_int(e.get("amount")) and e["amount"] <= 100)
F["f.card_max_30m"] = mk_max(("CARD_TXN",), K_card, 30)
F["f.card_max_120m"] = mk_max(("CARD_TXN",), K_card, 120, cur=True)
for n in (20, 30, 45, 60):
    F[f"f.failed_logins_{n}m"] = mk_count(("LOGIN",), K_cust, n, flt=FAILED)
F["f.failed_25m"] = mk_count(("LOGIN",), K_cust, 25, flt=FAILED)
F["f.dev_fail_30m"] = mk_count(("LOGIN",), K_dev, 30, flt=FAILED)
F["f.devices_60m"] = mk_distinct(("LOGIN",), K_cust, 60, lambda e: e.get("device_id"))
F["f.dev_people_60m"] = mk_distinct(("LOGIN", "TRANSFER"), K_dev, 60, lambda e: sub(e, "customer", "id"))
F["f.dev_big_60m"] = mk_count(("TRANSFER", "MFS_CASHOUT"), K_dev, 60,
                              flt=lambda e: is_int(e.get("amount")) and e["amount"] >= 10000)
F["f.cust_amt_60m"] = mk_sum(("TRANSFER", "LOGIN"), K_cust, 60)
F["f.cp_senders_30m"] = mk_distinct(("TRANSFER",), K_cp, 30, lambda e: e.get("account_id"), cur=True)
F["f.senders_15m"] = mk_distinct(("TRANSFER",), K_cp, 15, lambda e: e.get("account_id"), cur=True)
F["f.senders_to_cp_60m"] = mk_distinct(("TRANSFER",), K_cp, 60, lambda e: e.get("account_id"), cur=True)
F["f.payers_60m"] = mk_distinct(("TRANSFER",), K_cp, 60, lambda e: e.get("account_id"))
F["f.mins_since_sim_swap"] = mk_since(("SIM_SWAP",), K_cust)
F["f.mins_since_device_change"] = mk_since(("DEVICE_CHANGE",), K_cust)
F["f.mins_since_reset"] = mk_since(("PASSWORD_RESET",), K_cust)
F["f.mins_since_login"] = mk_since(("LOGIN",), K_cust, OK_LOGIN)
F["f.mins_since_fail"] = mk_since(("LOGIN",), K_cust, FAILED)
F["f.last_memo"] = mk_last(("TRANSFER",), K_acc, lambda e: e.get("memo"))
F["f.last_out_memo"] = mk_last(("TRANSFER", "MFS_CASHOUT"), K_acc, lambda e: e.get("memo"))
F["f.last_reset_method"] = mk_last(("PASSWORD_RESET",), K_cust, lambda e: e.get("method"))
F["f.new_device"] = mk_last(("DEVICE_CHANGE",), K_cust, lambda e: e.get("new_device_id"))

# ---- built-in facts ----
def b_balance(ev, s):
    return s.balances.get(ev["account_id"]) if ev["type"] in MONEY_OUT else None
def b_hour(ev, s):
    return int(ev["ts"][11:13]) if ev["type"] in MONEY_OUT else None
def b_geo_home(ev, s):
    if ev["type"] in MONEY_OUT and ev.get("geo") is not None:
        return ev["geo"] == ev["customer"]["home_geo"]
    return None
def b_pct(ev, s):
    if ev["type"] not in MONEY_OUT:
        return None
    return ev["amount"] * 100 // max(1, ev["customer"]["avg_monthly_out"])
def b_new(ev, s):
    return (ev["counterparty"]["first_seen"] is None) if ev["type"] == "TRANSFER" else None
def b_first_days(ev, s):
    if ev["type"] != "TRANSFER" or ev["counterparty"]["first_seen"] is None:
        return None
    return (date.fromisoformat(ev["ts"][:10]) - date.fromisoformat(ev["counterparty"]["first_seen"])).days
def b_confirmed(ev, s):
    return (ev["counterparty"]["account_id"] in s.fraud_payees) if ev["type"] == "TRANSFER" else None
def b_mins_bene(ev, s):
    if ev["type"] != "TRANSFER":
        return None
    cust, cp = ev["customer"]["id"], ev["counterparty"]["account_id"]
    for e, _ in reversed(s.history):
        if e["type"] == "BENEFICIARY_ADD" and sub(e, "customer", "id") == cust \
                and sub(e, "beneficiary", "account_id") == cp:
            return int((pts(ev["ts"]) - pts(e["ts"])) // 60)
    return None

BUILTINS = {
    "account.balance": b_balance, "txn.hour": b_hour, "txn.geo_is_home": b_geo_home,
    "txn.amount_pct_of_monthly_avg": b_pct, "counterparty.is_new": b_new,
    "counterparty.first_seen_days": b_first_days, "counterparty.confirmed_fraud": b_confirmed,
    "counterparty.mins_since_beneficiary_add": b_mins_bene,
}

def ev_path(ev, name):
    cur = ev
    for part in name[6:].split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return None if isinstance(cur, (dict, list)) else cur

# ---- operators (Rule Language 1.4) ----
def same_type(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return True
    return isinstance(a, str) and isinstance(b, str)

def nfc(x):
    return unicodedata.normalize("NFC", x).lower()

def leaf(f, op, v):
    if op == "is_missing":
        return f is None
    if f is None:
        return False
    if op in ("eq", "neq"):
        if not same_type(f, v):
            return False
        return f == v if op == "eq" else f != v
    if op in ("gt", "gte", "lt", "lte"):
        if not is_int(f) or not is_int(v):
            return False
        return {"gt": f > v, "gte": f >= v, "lt": f < v, "lte": f <= v}[op]
    if op in ("in", "not_in"):
        if not isinstance(v, list):
            return False
        hit = any(same_type(f, x) and f == x for x in v)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(f, str) or not isinstance(v, list):
            return False
        fl = nfc(f)
        return any(isinstance(x, str) and nfc(x) in fl for x in v)
    return False

def eval_cond(c, get):
    if "all" in c:
        return all(eval_cond(x, get) for x in c["all"])
    if "any" in c:
        return any(eval_cond(x, get) for x in c["any"])
    if "not" in c:
        return not eval_cond(c["not"], get)
    return leaf(get(c["fact"]), c["op"], c.get("value"))

def collect(c, names):
    if "all" in c or "any" in c:
        for x in c.get("all", c.get("any")):
            collect(x, names)
    elif "not" in c:
        collect(c["not"], names)
    else:
        names.add(c["fact"])


class RuleEngine:
    def __init__(self):
        self.rules = []
        self.default = {"decision": "APPROVE", "reason": "NONE"}
        self.fact_names = []

    def load(self, compiled):
        self.default = compiled["default"]
        self.rules = compiled["rules"]
        names = set()
        for r in self.rules:
            collect(r["when"], names)
        self.fact_names = sorted(n for n in names
                                 if not n.startswith("event.") and (n in BUILTINS or n in F))

    def evaluate(self, ev, s):
        cache = {}
        def get(name):
            if name in cache:
                return cache[name]
            try:
                if name.startswith("event."):
                    v = ev_path(ev, name)
                elif name in BUILTINS:
                    v = BUILTINS[name](ev, s)
                elif name in F:
                    v = F[name](ev, s)
                else:
                    v = None
            except Exception as e:
                print("fact error", name, repr(e))
                v = None
            cache[name] = v
            return v

        facts = {n: get(n) for n in self.fact_names}
        matched, hits = [], []
        for r in self.rules:
            try:
                ok = eval_cond(r["when"], get)
            except Exception as e:
                print("rule error", r["id"], repr(e))
                ok = False
            if ok:
                matched.append(r["id"])
                hits.append(r)
                if r["stop"]:
                    break
        if not hits:
            d = self.default
            return {"decision": d["decision"], "reasons": [d["reason"]],
                    "matched": [], "facts": facts, "freeze": False}
        # ASSUMPTION (not stated in the PDFs): final decision = most severe matched outcome;
        # reasons = reasons of the matched rules that have that decision, in evaluation order.
        best = max((h["then"]["decision"] for h in hits), key=lambda x: SEVERITY[x])
        reasons = []
        for h in hits:
            r = h["then"]["reason"]
            if h["then"]["decision"] == best and r != "NONE" and r not in reasons:
                reasons.append(r)
        if not reasons:
            reasons = ["NONE"]
        freeze = best == "DECLINE" and any(h["then"].get("freeze") for h in hits
                                           if h["then"]["decision"] == "DECLINE")
        return {"decision": best, "reasons": reasons, "matched": matched,
                "facts": facts, "freeze": freeze}
