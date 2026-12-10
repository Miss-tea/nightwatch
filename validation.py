import re
from datetime import datetime

class Bad(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

ENVELOPE = ["session_id", "seq", "type", "ts", "received_at"]
REQ = {
    "ANALYST_VERDICT": ["ref_seq", "verdict"],
    "BENEFICIARY_ADD": ["customer", "beneficiary"],
    "BILL_PAY": ["customer", "account_id", "amount", "biller_category"],
    "CARD_TXN": ["customer", "account_id", "amount", "card_id", "merchant", "entry_mode"],
    "DEVICE_CHANGE": ["customer", "old_device_id", "new_device_id"],
    "LOGIN": ["customer", "device_id", "geo", "success"],
    "MFS_CASHOUT": ["customer", "account_id", "amount", "agent_id", "geo"],
    "PASSWORD_RESET": ["customer", "device_id", "method"],
    "REMITTANCE_IN": ["customer", "account_id", "amount", "source_country"],
    "RULES_UPDATE": ["rules"],
    "SALARY_CREDIT": ["customer", "account_id", "amount", "source"],
    "SESSION_END": [],
    "SESSION_START": ["config"],
    "SIM_SWAP": ["customer"],
    "TRANSFER": ["customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"],
}
BLOCKS = {
    "customer": ["id", "segment", "age_band", "account_age_days", "last_active_days",
                 "avg_monthly_out", "home_geo"],
    "merchant": ["id", "category", "country"],
    "beneficiary": ["account_id", "bank", "name"],
}
CONFIG_KEYS = ["night_start", "night_end", "hold_capacity_per_hour",
               "gap_timeout_ms", "accounts", "rules"]
STR_FIELDS = ["account_id", "device_id", "geo", "agent_id", "card_id", "biller_category",
              "source", "source_country", "old_device_id", "new_device_id", "method"]
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)

def valid_ts(v):
    if not isinstance(v, str) or not TS_RE.match(v):
        return False
    try:
        datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
        return True
    except ValueError:
        return False

def need(d, keys):
    for k in keys:
        if k not in d or d[k] is None:
            raise Bad(400, "MISSING_FIELD")

def invalid():
    raise Bad(400, "INVALID_FIELD")


def validate(ev):
    # 1. presence
    need(ev, ENVELOPE)
    t = ev["type"]
    if not isinstance(t, str):
        invalid()
    if t not in REQ:
        raise Bad(400, "UNKNOWN_TYPE")
    need(ev, REQ[t])
    for blk, keys in BLOCKS.items():
        if blk in REQ[t]:
            if not isinstance(ev[blk], dict):
                invalid()
            need(ev[blk], keys)
    if "counterparty" in REQ[t]:
        cp = ev["counterparty"]
        if not isinstance(cp, dict):
            invalid()
        if "first_seen" not in cp:
            raise Bad(400, "MISSING_FIELD")
        need(cp, ["account_id", "bank", "name"])
    if t == "SESSION_START":
        cfg = ev["config"]
        if not isinstance(cfg, dict):
            invalid()
        need(cfg, CONFIG_KEYS)
        if not isinstance(cfg["accounts"], list):
            invalid()
        for a in cfg["accounts"]:
            if not isinstance(a, dict):
                invalid()
            need(a, ["account_id", "customer_id", "balance"])

    # 2. types and values
    if not isinstance(ev["session_id"], str):
        invalid()
    if not is_int(ev["seq"]) or ev["seq"] < 1:
        invalid()
    if not valid_ts(ev["ts"]) or not valid_ts(ev["received_at"]):
        invalid()
    if "amount" in REQ[t] and (not is_int(ev["amount"]) or ev["amount"] <= 0):
        invalid()
    for k in STR_FIELDS:
        if k in REQ[t] and not isinstance(ev[k], str):
            invalid()
    if t == "TRANSFER" and ev["rail"] not in ("NPSB", "BEFTN", "RTGS", "INTERNAL"):
        invalid()
    if t == "CARD_TXN" and ev["entry_mode"] not in ("ONLINE", "POS"):
        invalid()
    if t == "LOGIN" and not isinstance(ev["success"], bool):
        invalid()
    if t == "ANALYST_VERDICT":
        if not is_int(ev["ref_seq"]) or ev["verdict"] not in ("FRAUD", "LEGIT"):
            invalid()
    if "memo" in ev and ev["memo"] is not None and not isinstance(ev["memo"], str):
        invalid()
    if "customer" in REQ[t]:
        c = ev["customer"]
        if c["segment"] not in SEGMENTS or c["age_band"] not in AGE_BANDS:
            invalid()
        for k in ("account_age_days", "last_active_days", "avg_monthly_out"):
            if not is_int(c[k]) or c[k] < 0:
                invalid()
    if "counterparty" in REQ[t]:
        fs = ev["counterparty"]["first_seen"]
        if fs is not None and (not isinstance(fs, str) or not DATE_RE.match(fs)):
            invalid()
    if t == "SESSION_START":
        cfg = ev["config"]
        if not valid_ts(cfg["night_start"]) or not valid_ts(cfg["night_end"]):
            invalid()
        if not is_int(cfg["hold_capacity_per_hour"]) or cfg["hold_capacity_per_hour"] < 0:
            invalid()
        if not is_int(cfg["gap_timeout_ms"]) or cfg["gap_timeout_ms"] < 0:
            invalid()
        for a in cfg["accounts"]:
            if not is_int(a["balance"]):
                invalid()
