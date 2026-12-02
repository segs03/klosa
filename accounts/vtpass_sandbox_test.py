# vtpass_sandbox_test.py  -  python vtpass_sandbox_test.py
# Runs ONE test airtime purchase per network in the VTpass SANDBOX and prints the Request IDs of the successful ones.
# It can only talk to sandbox.vtpass.com, so it cannot spend real money.
# Use the SANDBOX keys from your sandbox.vtpass.com account (not your live keys).
#
# Why this version differs: sending the same phone number and amount to four networks one after another
# made VTpass answer code 019 (LIKELY DUPLICATE TRANSACTION) for three of them. Now every network gets
# its own amount, the script waits between purchases, and a 019 is retried with a new amount and a new
# Request ID after a pause. A failed Request ID is never reused.
import getpass
import json
import os
import random
import string
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://sandbox.vtpass.com/api"
SANDBOX_PHONE = "08011111111"       # VTpass's sandbox number that always succeeds
NETWORKS = {"MTN": "mtn", "Airtel": "airtel", "Glo": "glo", "9mobile": "etisalat"}
# One phone per network. The sandbox success number is the same for all, so change an entry only if
# VTpass gives you another sandbox number for that network.
PHONES = {name: SANDBOX_PHONE for name in NETWORKS}
AMOUNTS = {"MTN": 100, "Airtel": 150, "Glo": 200, "9mobile": 250}    # different amounts: no two requests look alike
GAP_SECONDS = int(os.environ.get("VTPASS_GAP_SECONDS", "60"))        # pause between networks
RETRIES = 2                                                          # extra tries after a 019
DUPLICATE = "019"
LAGOS = timezone(timedelta(hours=1))  # Africa/Lagos is UTC+1 all year


def new_request_id():
    """VTpass format: the current Lagos time as YYYYMMDDHHMM, then random letters and digits."""
    stamp = datetime.now(LAGOS).strftime("%Y%m%d%H%M")
    return stamp + "".join(random.choices(string.ascii_letters + string.digits, k=8))


def as_dict(text):
    """Always return a dict, whatever VTpass sent back (an object, a bare string, a list, or HTML)."""
    try:
        parsed = json.loads(text)
    except ValueError:
        return {"raw": text.strip()[:300]}
    return parsed if isinstance(parsed, dict) else {"raw": parsed}


def post_json(path, headers, body):
    request = urllib.request.Request(f"{BASE}/{path}", data=json.dumps(body).encode(), method="POST",
                                     headers={**headers, "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            return response.status, as_dict(response.read().decode(errors="replace"))
    except urllib.error.HTTPError as error:
        return error.code, as_dict(error.read().decode(errors="replace"))
    except Exception as error:
        return 0, {"error": str(error)}


def status_of(data):
    return ((data.get("content") or {}).get("transactions") or {}).get("status")


def pause(seconds, why):
    for left in range(seconds, 0, -1):
        sys.stdout.write(f"\r         waiting {left:>3}s {why}   ")
        sys.stdout.flush()
        time.sleep(1)
    sys.stdout.write("\r" + " " * 60 + "\r")


def buy(name, service, headers):
    """One network: try, and on a duplicate warning wait and try again with a new amount and a new Request ID."""
    amount = AMOUNTS[name]
    for attempt in range(RETRIES + 1):
        rid = new_request_id()
        http, data = post_json("pay", headers, {"request_id": rid, "serviceID": service,
                                                "amount": amount, "phone": PHONES[name]})
        print(f"{name:8} HTTP {http}  code={data.get('code')}  ₦{amount}  "
              f"{data.get('response_description', data.get('error', ''))}  status={status_of(data)}")
        if "raw" in data:
            print(f"         VTpass said: {data['raw']}")
        if data.get("code") == "000" and status_of(data) in ("delivered", "pending"):
            _, again = post_json("requery", headers, {"request_id": rid})     # prove the ID can be looked up
            print(f"         requery: code={again.get('code')} status={status_of(again)}")
            return rid
        if data.get("code") == DUPLICATE and attempt < RETRIES:
            amount += 10 * (attempt + 1)
            pause(GAP_SECONDS, "(duplicate warning, trying again)")
            continue
        return None
    return None


def main():
    api_key = os.environ.get("VTPASS_API_KEY") or getpass.getpass("Sandbox api-key: ").strip()
    secret = os.environ.get("VTPASS_SECRET_KEY") or getpass.getpass("Sandbox secret-key (SK_...): ").strip()
    headers = {"api-key": api_key, "secret-key": secret}
    good = []
    for number, (name, service) in enumerate(NETWORKS.items()):
        if number:
            pause(GAP_SECONDS, "before the next network")
        rid = buy(name, service, headers)
        if rid:
            good.append((name, rid))
    print("\nRequest IDs to use on the go-live form (successful ones only):")
    for name, rid in good:
        print(f"  {name:8} {rid}")
    if len(good) < len(NETWORKS):
        print("\nSome networks did not succeed. Do not use IDs from failed tests. Check the code/response above.")


if __name__ == "__main__":
    main()
