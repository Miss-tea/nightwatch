import os, re, json, asyncio
import httpx

SEV = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
           "CARD_TESTING", "DORMANT_REACTIVATION", "NONE"}
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
CACHE = {}          # rule text -> compiled {"when","then","stop"}  (shared by all nights)

SYSTEM_PROMPT = r"""
You translate ONE spoken fraud rule (English) into an exact JSON rule. Output ONLY a JSON object. No prose, no code fences.

Schema:
{"when": CONDITION, "then": {"decision": "APPROVE"|"HOLD"|"DECLINE", "reason": "ACCOUNT_TAKEOVER"|"MULE_ACTIVITY"|"SOCIAL_ENGINEERING_SCAM"|"CARD_TESTING"|"DORMANT_REACTIVATION"|"NONE", "freeze": true|false}, "stop": true|false}
CONDITION = {"fact": KEYWORD, "op": OP, "value": VALUE} | {"all": [CONDITION, ...]} | {"any": [CONDITION, ...]} | {"not": CONDITION}
OP = eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing

WORDING -> MEANING
- "X or more", "at least X" -> gte.  "X or less", "no more than X" -> lte.  "more than X" -> gt.  "less than X" -> lt.
- "is not equal to", "is something other than" -> neq.
- "is one of" -> in (value is a list, even with one element). "is none of" -> not_in (list, even with one element).
- "contains any of these, ignoring case" -> contains_any (list of strings).
- "is missing or null" -> is_missing, value null.
- "it is not the case that ..." -> {"not": ...} over the whole group it covers.
- "both ... and ...", "all of these", "three things" -> all.  "either ... or ...", "any one of these" -> any.
- "all of an empty list of conditions are met" -> {"all": []}. "any of an empty list" -> {"any": []}. "one of an empty list of values" -> in with [].
- Nest exactly as spoken. Do not add conditions the text does not say. Do not drop any it says.
- Numbers stay exact integers (negatives allowed). Quoted text keeps exact case, spacing, Bangla. true/false are booleans.
- A value of a different type than the fact is named in the text: "the number 1" -> 1, 'the string "7000"' -> "7000", "true" -> true, "null" -> null. Keep exactly the stated type.
- Plain enum words: "sent by RTGS" -> event.rail eq "RTGS"; "elderly customers" -> event.customer.segment eq "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+"; entry modes ONLINE / POS; verdicts FRAUD / LEGIT.
- "the event is a transfer / login / ..." -> event.type eq "TRANSFER" / "LOGIN" / ... (types: LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD, TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY, SALARY_CREDIT, REMITTANCE_IN, ANALYST_VERDICT).
- Outcome: "approve it" APPROVE; "hold it (for the analysts)" HOLD; "decline it" DECLINE.
- Reason: "as an account takeover" ACCOUNT_TAKEOVER; "as mule activity" MULE_ACTIVITY; "as a social engineering scam" SOCIAL_ENGINEERING_SCAM; "as card testing" CARD_TESTING; "as a dormant reactivation" DORMANT_REACTIVATION; "with no fraud reason" NONE.
- freeze is true only if the text says "freeze the account", otherwise false.
- stop is true for "don't check any further rules", false for "keep checking the rest".
- If the text mentions something that is NOT in the keyword lists below (a risk score, a window not listed, ...), use the fact name "unknown.<short_snake_case>" for it. It will count as missing. NEVER invent keywords and NEVER substitute a similar one.

EVENT FIELDS (fact = "event.<path>"):
event.type, event.amount, event.account_id, event.customer.id, event.customer.segment (STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL), event.customer.age_band (18-25|26-35|36-45|46-59|60+), event.customer.account_age_days, event.customer.last_active_days, event.customer.avg_monthly_out, event.customer.home_geo, event.geo, event.device_id, event.rail (NPSB|BEFTN|RTGS|INTERNAL), event.memo, event.counterparty.account_id, event.counterparty.bank, event.counterparty.name, event.counterparty.first_seen, event.agent_id, event.card_id, event.merchant.id, event.merchant.category, event.merchant.country, event.entry_mode, event.biller_category, event.source, event.source_country, event.success, event.old_device_id, event.new_device_id, event.method, event.beneficiary.account_id, event.beneficiary.bank, event.beneficiary.name, event.ref_seq, event.verdict

BUILT-IN FACTS:
account.balance = what the customer could still spend from the account just before this event
txn.hour = hour of the day in Dhaka, 0-23
txn.geo_is_home = whether the place of the event is exactly the customer's usual place (boolean)
txn.amount_pct_of_monthly_avg = the amount as a whole-number percentage of the customer's average monthly outgoing amount
counterparty.is_new = transfer to a payee the customer never paid before (boolean)
counterparty.first_seen_days = days ago the customer first paid this payee
counterparty.confirmed_fraud = analysts confirmed this payee as a fraudster (boolean)
counterparty.mins_since_beneficiary_add = full minutes since the customer added this payee as a beneficiary

FEATURES ("outgoing payments" ALWAYS means transfers, MFS cash-outs, card payments and bill payments):
f.out_count_10m / f.out_count_15m / f.out_count_20m / f.out_count_25m / f.out_count_30m / f.out_cnt_60m = number of outgoing payments from the same account in the N minutes before this one (this one not counted)
f.out_sum_15m / f.out_sum_30m / f.out_sum_60m / f.out_sum_90m = total Taka of outgoing payments from the same account in the N minutes before this one (this one not counted)
f.out_sum_30m_inc = same total for 30 minutes but this event IS included
f.out_new_sum_90m = total Taka of earlier transfers from the account in the 90 minutes before, to payees never paid before
f.mins_since_out = whole minutes since the account's latest outgoing payment
f.tr_max_60m = largest earlier transfer amount from the same account in the 60 minutes before
f.cashouts_10m = number of earlier MFS cash-outs of the same account in 10 minutes
f.cash_count_60m = number of earlier MFS cash-outs of the same CUSTOMER in 60 minutes
f.cash_max_45m = largest earlier MFS cash-out amount of the same account in 45 minutes
f.agents_90m = number of different MFS agents among cash-outs of the account in 90 minutes, this event INCLUDED
f.bills_20m = number of earlier bill payments of the account in 20 minutes
f.card_cnt_5m / f.card_count_10m / f.card_txn_15m / f.card_30m = number of earlier card payments on the same card in 5 / 10 / 15 / 30 minutes
f.small_card_10m = number of earlier card payments on the same card of 100 Taka or less in 10 minutes
f.card_max_30m = largest earlier card payment amount on the same card in 30 minutes (this one not counted)
f.card_max_120m = largest card payment amount on the same card in 120 minutes, this event INCLUDED
f.failed_logins_20m / f.failed_logins_30m / f.failed_logins_45m / f.failed_logins_60m / f.failed_25m = number of failed logins of the same customer in the N minutes before this event
f.dev_fail_30m = failed logins on the same device in 30 minutes
f.devices_60m = number of different devices the customer logged in from in 60 minutes
f.dev_people_60m = number of different customers who logged in or sent transfers from the same device in 60 minutes
f.dev_big_60m = number of earlier transfers or MFS cash-outs from the same device of 10000 Taka or more in 60 minutes
f.cust_amt_60m = total amount of the customer's earlier transfers in 60 minutes (logins have no amount and are skipped)
f.cp_senders_30m = number of different sender accounts that sent transfers to the same payee account in 30 minutes, this one INCLUDED
f.senders_15m = same, 15 minutes, this one INCLUDED
f.senders_to_cp_60m = same, 60 minutes, this one INCLUDED
f.payers_60m = same payee, 60 minutes, this one NOT counted
f.mins_since_sim_swap / f.mins_since_device_change / f.mins_since_reset (password reset) / f.mins_since_login (successful login) / f.mins_since_fail (failed login) = whole minutes since the customer's latest such event
f.last_memo = memo of the account's latest earlier transfer
f.last_out_memo = memo of the account's latest earlier transfer or MFS cash-out
f.last_reset_method = method of the customer's latest password reset
f.new_device = the new device of the customer's latest device change

EXAMPLE
Text: If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.
JSON: {"when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": true}, {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}, "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true}, "stop": true}
Text: If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.
JSON: {"when": {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}, "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": false}, "stop": false}
"""

_client = None
def client():
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=5.0)
    return _client

def has_key():
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("GEMINI_API_KEY"))

async def llm_text(user):
    if os.environ.get("GEMINI_API_KEY"):
        model = os.environ.get("LLM_MODEL", "gemini-2.0-flash")     # check the current name in AI Studio
        r = await client().post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            params={"key": os.environ["GEMINI_API_KEY"]},
            json={"systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                  "contents": [{"parts": [{"text": user}]}],
                  "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}})
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]
    r = await client().post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"],
                 "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": os.environ.get("LLM_MODEL", "claude-sonnet-5-5"), "max_tokens": 1500,
              "system": SYSTEM_PROMPT, "messages": [{"role": "user", "content": user}]})
    r.raise_for_status()
    return r.json()["content"][0]["text"]

def parse_json(t):
    t = re.sub(r"```(?:json)?", "", t).strip()
    return json.loads(t[t.find("{"): t.rfind("}") + 1])

def valid_cond(c, d=0):
    if not isinstance(c, dict) or d > 8:
        return False
    if "all" in c or "any" in c:
        L = c["all"] if "all" in c else c["any"]
        return isinstance(L, list) and all(valid_cond(x, d + 1) for x in L)
    if "not" in c:
        return valid_cond(c["not"], d + 1)
    return isinstance(c.get("fact"), str) and c.get("op") in OPS

def valid_rule(o):
    try:
        t = o["then"]
        return (valid_cond(o["when"]) and t["decision"] in SEV and t["reason"] in REASONS
                and isinstance(t.get("freeze", False), bool) and isinstance(o["stop"], bool))
    except Exception:
        return False

# ---------- fallback: tiny regex parser (Night 0 style only; teammate extends it) ----------
def lf(fact, op, value):
    return {"fact": fact, "op": op, "value": value}

def fallback_compile(text):
    t = text.lower().replace("\u2019", "'")
    atoms = []
    def add(rx, build):
        for m in re.finditer(rx, t):
            atoms.append((m.start(), build(m)))
    add(r"sim[^,.:;]*?(\d+) minutes? ago or less", lambda m: lf("f.mins_since_sim_swap", "lte", int(m.group(1))))
    add(r"never paid", lambda m: lf("counterparty.is_new", "eq", True))
    add(r"amount is (?:at least )?(\d+)(?: taka)?(?: or more)?", lambda m: lf("event.amount", "gte", int(m.group(1))))
    add(r"(?:at least )?(\d+)(?: or more)? outgoing payments?.*?in the (\d+) minutes? before",
        lambda m: lf(f"f.out_count_{m.group(2)}m", "gte", int(m.group(1))))
    add(r"failed to log in (\d+)(?: or more)? times? in the (\d+) minutes",
        lambda m: lf(f"f.failed_logins_{m.group(2)}m", "gte", int(m.group(1))))
    atoms.sort(key=lambda a: a[0])
    either = t.find("either")
    and_part = [a[1] for a in atoms if either < 0 or a[0] < either]
    or_part = [a[1] for a in atoms if either >= 0 and a[0] >= either]
    dm = re.search(r"\b(decline|hold|approve)\b", t)
    if not atoms or not dm:
        return None
    reason = "NONE"
    for w, code in (("account takeover", "ACCOUNT_TAKEOVER"), ("mule", "MULE_ACTIVITY"),
                    ("social engineering", "SOCIAL_ENGINEERING_SCAM"), ("card testing", "CARD_TESTING"),
                    ("dormant", "DORMANT_REACTIVATION")):
        if w in t:
            reason = code
            break
    when = {"all": and_part + ([{"any": or_part}] if or_part else [])}
    return {"when": when,
            "then": {"decision": dm.group(1).upper(), "reason": reason, "freeze": "freeze the account" in t},
            "stop": "further rules" in t}

async def compile_text(rule):
    text = rule["text"]
    if text in CACHE:
        return CACHE[text]
    out = None
    if has_key():
        for _ in range(2):
            try:
                out = parse_json(await llm_text(f"Rule text:\n{text}\n\nReturn the JSON object only."))
                if valid_rule(out):
                    break
                out = None
            except Exception as e:
                print("LLM error:", repr(e))
                out = None
    if out is None:
        out = fallback_compile(text)
    if out is None:
        print("WARNING: could not compile rule", rule.get("id"), "->", text)
        return None
    out["then"].setdefault("freeze", False)
    CACHE[text] = out
    return out

async def compile_ruleset(rs):
    rules = [r for r in rs.get("rules", []) if r.get("enabled", True)]
    async def one(r):
        try:
            return await asyncio.wait_for(compile_text(r), 6.0)
        except Exception as e:
            print("compile failed", r.get("id"), repr(e))
            return None
    results = await asyncio.gather(*[one(r) for r in rules])
    compiled = [{"id": r["id"], "priority": r["priority"], "when": c["when"],
                 "then": c["then"], "stop": c["stop"]}
                for r, c in zip(rules, results) if c]
    compiled.sort(key=lambda c: (c["priority"], c["id"]))
    return {"default": rs.get("default") or {"decision": "APPROVE", "reason": "NONE"},
            "rules": compiled}
