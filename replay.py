import json, sys, time, uuid, threading, requests

path = sys.argv[1]
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
night = json.load(open(path, encoding="utf-8"))
sid = "S-" + uuid.uuid4().hex[:6]          # fresh session every run
for d in night["deliveries"]:
    d["event"]["session_id"] = sid

def post(ev):
    r = requests.post(BASE + "/decide", json=ev, timeout=10)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {}

def check(d, status, body):
    errs = []
    if status != d["status"]:
        return [f"status {status} != {d['status']}"]
    exp = d["body"]
    if status != 200:
        if body.get("error") != exp.get("error"):
            errs.append(f"error {body.get('error')} != {exp.get('error')}")
        return errs
    for k in ("decision", "reason_codes", "matched_rules", "actions"):
        if body.get(k) != exp.get(k):
            errs.append(f"{k}: got {body.get(k)} expected {exp.get(k)}")
    if exp.get("balance_after") is not None and body.get("balance_after") != exp["balance_after"]:
        errs.append(f"balance_after: got {body.get('balance_after')} expected {exp['balance_after']}")
    for fk, fv in (exp.get("facts") or {}).items():
        got = (body.get("facts") or {}).get(fk, "<missing>")
        if got != fv:
            errs.append(f"fact {fk}: got {got} expected {fv}")
    return errs

# group deliveries into steps (single, or an out-of-order block)
steps, cur = [], None
for d in night["deliveries"]:
    if d["wave"] == "seq":
        cur = None
        steps.append([d])
    else:
        key = (d["wave"], d.get("block", 0))
        if cur is None or cur[0] != key:
            cur = (key, [])
            steps.append(cur[1])
        cur[1].append(d)

passed = failed = 0
for step in steps:
    if len(step) > 1:
        blk = step[0].get("block", 0)
        order = night["waves"][blk]["order"]
        step.sort(key=lambda d: order.index(d["event"]["seq"]))
    results = {}
    def run(d, delay):
        time.sleep(delay)
        results[d["event"]["seq"]] = post(d["event"])
    ths = [threading.Thread(target=run, args=(d, i * 0.05)) for i, d in enumerate(step)]
    for t in ths: t.start()
    for t in ths: t.join()
    for d in step:
        seq = d["event"]["seq"]
        status, body = results[seq]
        errs = check(d, status, body)
        if errs:
            failed += 1
            print(f"FAIL seq {seq} ({d['event']['type']}):")
            for e in errs: print("    ", e)
        else:
            passed += 1
            print(f"ok   seq {seq} ({d['event']['type']})")
print(f"\n{passed} passed, {failed} failed")
