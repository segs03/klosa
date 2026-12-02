"""Runs the VTpass SANDBOX tests for electricity, TV, data, internet and education, and prints the
request IDs of the successful ones for the go-live form.

Setup (keys are read from the environment and never printed):
    export VTPASS_API_KEY=...
    export VTPASS_PUBLIC_KEY=PK_...
    export VTPASS_SECRET_KEY=SK_...
    # optional: export VTPASS_BASE_URL=https://sandbox.vtpass.com/api

Run:
    python vtpass_sandbox_products.py                    # every group
    python vtpass_sandbox_products.py electricity tv     # only some groups
    python vtpass_sandbox_products.py --all-discos       # electricity: every distribution company
    python vtpass_sandbox_products.py --only "jamb de"   # re-run a single test by name
    python vtpass_sandbox_products.py --list             # show what would run

Groups: electricity, tv, data, internet, education

It refuses to run against anything that is not the sandbox, because these calls would spend real money.

Why 019 (LIKELY DUPLICATE TRANSACTION) used to appear: every test sends the same sandbox phone number, so
purchases fired back to back look like repeats to VTpass. Now the script waits between purchases, and when
a 019 still comes back it waits longer and retries with a NEW Request ID and a different amount/variation.
A failed Request ID is never reused. Tune with VTPASS_GAP_SECONDS (default 30) and VTPASS_RETRY_WAIT (default 65).
"""
import json
import os
import random
import string
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = os.environ.get("VTPASS_BASE_URL", "https://sandbox.vtpass.com/api").rstrip("/")
API_KEY = os.environ.get("VTPASS_API_KEY", "")
PUBLIC_KEY = os.environ.get("VTPASS_PUBLIC_KEY", "")
SECRET_KEY = os.environ.get("VTPASS_SECRET_KEY", "")
LAGOS = timezone(timedelta(hours=1))
GAP_SECONDS = int(os.environ.get("VTPASS_GAP_SECONDS", "30"))      # pause between purchases
RETRY_WAIT = int(os.environ.get("VTPASS_RETRY_WAIT", "65"))        # pause before retrying a 019
RETRIES = 2                                                        # extra tries after a 019
DUPLICATE, NOT_WHITELISTED = "019", "028"
ALIASES = {"utme": ("utme",), "de": ("de", "direct-entry", "direct_entry", "direct")}   # JAMB variation codes to accept
PHONE = "08011111111"                 # the sandbox test phone number
PREPAID_METER, POSTPAID_METER = "1111111111111", "1010101010101"
SMARTCARD = "1212121212"

DISCOS_DEFAULT = ["ikeja-electric", "eko-electric", "abuja-electric", "portharcourt-electric"]
DISCOS_ALL = ["ikeja-electric", "eko-electric", "abuja-electric", "kano-electric", "portharcourt-electric",
              "jos-electric", "ibadan-electric", "kaduna-electric", "enugu-electric", "benin-electric",
              "aba-electric", "yola-electric"]


def request_id():
    """YYYYMMDDHHII in Lagos time, then any letters or digits (VTpass needs 12 or more characters)."""
    return datetime.now(LAGOS).strftime("%Y%m%d%H%M") + "".join(random.choices(string.ascii_letters + string.digits, k=8))


def call(method, path, payload=None, query=None):
    url = f"{BASE}/{path}" + ("?" + urlencode(query) if query else "")
    headers = {"api-key": API_KEY, "Content-Type": "application/json", "User-Agent": "klosa-bank/1.0"}
    headers["public-key" if method == "GET" else "secret-key"] = PUBLIC_KEY if method == "GET" else SECRET_KEY
    data = json.dumps(payload).encode() if payload is not None else None
    try:
        with urlopen(Request(url, data=data, method=method, headers=headers), timeout=60) as r:
            raw, status = r.read(), r.status
    except HTTPError as e:
        raw, status = e.read(), e.code
    except (URLError, TimeoutError) as e:
        return 0, {"error": str(getattr(e, "reason", e))}
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:
        return status, {"error": "not JSON: " + raw[:120].decode("utf-8", "replace")}


def variations(service_id):
    _, body = call("GET", "service-variations", query={"serviceID": service_id})
    content = body.get("content") or {}
    return content.get("variations") or content.get("varations") or []     # the WAEC docs spell it "varations"


def cases(groups, all_discos):
    out = []
    if "electricity" in groups:
        for d in (DISCOS_ALL if all_discos else DISCOS_DEFAULT):
            out.append({"group": "electricity", "name": f"{d} prepaid", "service": d, "verify": {"billersCode": PREPAID_METER, "type": "prepaid"},
                        "pay": {"billersCode": PREPAID_METER, "variation_code": "prepaid", "amount": 2000, "phone": PHONE}})
            out.append({"group": "electricity", "name": f"{d} postpaid", "service": d, "verify": {"billersCode": POSTPAID_METER, "type": "postpaid"},
                        "pay": {"billersCode": POSTPAID_METER, "variation_code": "postpaid", "amount": 2000, "phone": PHONE}})
    if "tv" in groups:
        for s in ("dstv", "gotv", "startimes"):
            extra = {"subscription_type": "change"} if s in ("dstv", "gotv") else {}
            out.append({"group": "tv", "name": s, "service": s, "verify": {"billersCode": SMARTCARD}, "use_variation": True,
                        "pay": {"billersCode": SMARTCARD, "phone": PHONE, **extra}})
    if "data" in groups:
        for s in ("mtn-data", "airtel-data", "glo-data", "etisalat-data"):
            out.append({"group": "data", "name": s, "service": s, "use_variation": True, "pay": {"billersCode": PHONE, "phone": PHONE}})
    if "internet" in groups:
        out.append({"group": "internet", "name": "spectranet", "service": "spectranet", "use_variation": True,
                    "pay": {"billersCode": SMARTCARD, "phone": PHONE}})
        out.append({"group": "internet", "name": "smile-direct", "service": "smile-direct", "use_variation": True,
                    "pay": {"billersCode": PHONE, "phone": PHONE}})
    if "education" in groups:
        out.append({"group": "education", "name": "waec result checker", "service": "waec", "use_variation": True,
                    "pay": {"phone": PHONE, "quantity": 1}})
        out.append({"group": "education", "name": "waec registration", "service": "waec-registration", "use_variation": True,
                    "pay": {"phone": PHONE, "quantity": 1}})
        for kind in ("utme", "de"):
            # real codes are utme-mock, utme-no-mock and de, so match by prefix and verify with the code actually used
            out.append({"group": "education", "name": f"jamb {kind}", "service": "jamb", "verify": {"billersCode": "0123456789"},
                        "verify_type_from_variation": True, "pay": {"billersCode": "0123456789", "phone": PHONE}, "use_variation": kind})
    return out


def verified(body):
    content = body.get("content") or {}
    return body.get("code") == "000" and isinstance(content, dict) and not content.get("error") and content.get("WrongBillersCode") is not True


def pause(seconds, why=""):
    if not sys.stdout.isatty():
        print(f"  waiting {seconds}s {why}".rstrip())
        time.sleep(seconds)
        return
    for left in range(seconds, 0, -1):
        sys.stdout.write(f"\r\033[K  wait {left}s")      # short, so it never wraps on a narrow screen
        sys.stdout.flush()
        time.sleep(1)
    sys.stdout.write("\r\033[K")


def tx_of(body):
    return (body.get("content") or {}).get("transactions") or {}


def candidates_for(case, sid):
    """Variations this case may use, best first. Empty list = case has no variation. None = lookup found nothing."""
    if not case.get("use_variation"):
        return []
    options = variations(sid)
    token = case["use_variation"] if isinstance(case["use_variation"], str) else None
    if token:
        names = ALIASES.get(token, (token,))
        matched = [v for v in options if any((v.get("variation_code") or "") == n
                                             or (v.get("variation_code") or "").startswith(n + "-") for n in names)]
        if not matched:
            print(f"{case['name']:<28} codes VTpass lists for {sid}: {[v.get('variation_code') for v in options]}")
        options = matched
    return options or None


def run_case(case):
    """Returns (request_id or None, outcome) where outcome is ok, failed, skipped or unpaid (never reached /pay)."""
    sid = case["service"]
    name = f"{case['name']:<28}"
    options = candidates_for(case, sid)
    if options is None:
        print(f"{name} NO VARIATIONS for {sid} (matching {case.get('use_variation')!r}); check the serviceID on VTpass")
        return None, "unpaid"

    if case.get("verify"):
        verify = dict(case["verify"])
        if case.get("verify_type_from_variation"):
            verify["type"] = options[0]["variation_code"]
        status, body = call("POST", "merchant-verify", {"serviceID": sid, **verify})
        if not verified(body):
            print(f"{name} VERIFY FAILED  HTTP {status}  code={body.get('code')}  {body.get('response_description') or body.get('error') or body.get('content')}")
            return None, "unpaid"

    for attempt in range(RETRIES + 1):
        pay = dict(case["pay"])
        if options:                                   # a different variation on each retry means a different amount
            pick = options[attempt % len(options)]
            pay["variation_code"] = pick.get("variation_code")
            if pick.get("variation_amount") and "amount" not in pay:
                pay["amount"] = pick["variation_amount"]
        elif "amount" in pay:                         # fixed-amount case (electricity): nudge it on a retry
            pay["amount"] += 10 * attempt
        rid = request_id()                            # always a fresh Request ID
        status, body = call("POST", "pay", {"request_id": rid, "serviceID": sid, **pay})
        tx = tx_of(body)
        code = body.get("code")
        amount = tx.get("amount") or tx.get("unit_price") or pay.get("amount") or "?"
        print(f"{name} HTTP {status}  code={code}  \u20a6{amount}  {body.get('response_description') or body.get('error')}  status={tx.get('status')}")

        if code == NOT_WHITELISTED:                   # an account setting, not something a retry can fix
            print(f"{'':<28} -> ask VTpass support to whitelist '{sid}' on your sandbox account, then run this group again")
            return None, "skipped"
        if code == "000" and tx.get("status") == "delivered":
            time.sleep(1)
            _, again = call("POST", "requery", {"request_id": rid})
            print(f"{'':<28} requery: code={again.get('code')} status={tx_of(again).get('status')}")
            return rid, "ok"
        if code == DUPLICATE and attempt < RETRIES:
            print(f"{'':<28} duplicate warning, retrying with a new Request ID")
            pause(RETRY_WAIT, "before retry")
            continue
        return None, "failed"
    return None, "failed"


def main():
    args = sys.argv[1:]
    only = None
    if "--only" in args:                      # e.g. --only "jamb de"  (substring of the test name)
        i = args.index("--only")
        only = args[i + 1].lower() if i + 1 < len(args) else sys.exit("--only needs a name, e.g. --only \"jamb de\"")
        del args[i:i + 2]
    all_discos = "--all-discos" in args
    groups = [a for a in args if not a.startswith("--")] or ["electricity", "tv", "data", "internet", "education"]
    unknown = [g for g in groups if g not in ("electricity", "tv", "data", "internet", "education")]
    if unknown:
        sys.exit(f"Unknown group: {', '.join(unknown)}")
    todo = cases(groups, all_discos)
    if only:
        todo = [c for c in todo if only in c["name"].lower()]
    if "--list" in args:
        for c in todo:
            print(f"{c['group']:<12} {c['name']}")
        print(len(todo), "tests")
        return
    if "sandbox" not in BASE:
        sys.exit("Refusing to run: VTPASS_BASE_URL is not the sandbox. These tests would spend real money.")
    if not (API_KEY and PUBLIC_KEY and SECRET_KEY):
        sys.exit("Set VTPASS_API_KEY, VTPASS_PUBLIC_KEY and VTPASS_SECRET_KEY first.")

    done, failed, skipped, group, paid_last = [], [], [], None, False
    for case in todo:
        if case["group"] != group:
            group = case["group"]
            print(f"\n== {group}")
        if paid_last:
            pause(GAP_SECONDS, "before the next purchase")
        rid, outcome = run_case(case)
        paid_last = outcome != "unpaid"
        if outcome == "ok":
            done.append((case["name"], rid))
        elif outcome == "skipped":
            skipped.append(case["name"])
        else:
            failed.append(case["name"])
    print("\nRequest IDs to use on the go-live form (successful ones only):")
    for name, rid in done:
        print(f"  {name:<28} {rid}")
    if skipped:
        print("\nNot whitelisted on your VTpass account (contact VTpass, then re-run just that group):")
        for name in skipped:
            print(f"  {name}")
    if failed:
        print("\nDid not succeed (check the lines above):")
        for name in failed:
            print(f"  {name}")
    sys.exit(0 if not (failed or skipped) else 1)


if __name__ == "__main__":
    main()
