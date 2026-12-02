"""VTpass provider for the biller app.  Put it at  biller/providers/vtpass.py

Settings (all from environment variables, see the settings snippet):
    BILLER_PROVIDER      = "biller.providers.vtpass.VTpassProvider"
    VTPASS_ENV           = "sandbox" (default) or "live"
    VTPASS_API_KEY, VTPASS_PUBLIC_KEY, VTPASS_SECRET_KEY
    VTPASS_DISABLED      = comma separated VTpass service IDs to hide, e.g. "spectranet,smile-direct"

Rules this file follows:
  * The VTpass request_id is built from the order (created time in Lagos + order.reference), so the same
    order always sends the same request_id. A repeated call can never buy twice, and requery() finds it.
  * A network error or an answer we do not recognise is "pending", never "failed": money is only
    refunded when VTpass clearly says the purchase did not happen.
  * Prices come from VTpass's own variation list. The browser's amount is ignored for fixed-price products.
"""
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

from .base import BaseProvider, Result

log = logging.getLogger(__name__)

LAGOS = dt_timezone(timedelta(hours=1))                      # Africa/Lagos is UTC+1 all year
BASES = {"sandbox": "https://sandbox.vtpass.com/api", "live": "https://vtpass.com/api"}
VARIATION_TTL = 600                                          # seconds a plan list is cached
NOT_FOUND_GRACE = timedelta(minutes=10)                      # "no such request" is only trusted after this

# --- what we sell -----------------------------------------------------------------------------------------
NETWORKS = [("mtn", "MTN"), ("airtel", "Airtel"), ("glo", "Glo"), ("9mobile", "9mobile")]
VT_NETWORK = {"mtn": "mtn", "airtel": "airtel", "glo": "glo", "9mobile": "etisalat"}

DISCOS = [("ikeja-electric", "Ikeja Electric"), ("eko-electric", "Eko Electric"),
          ("abuja-electric", "Abuja Electric"), ("kano-electric", "Kano Electric"),
          ("portharcourt-electric", "Port Harcourt Electric"), ("jos-electric", "Jos Electric"),
          ("ibadan-electric", "Ibadan Electric"), ("kaduna-electric", "Kaduna Electric"),
          ("enugu-electric", "Enugu Electric"), ("benin-electric", "Benin Electric"),
          ("yola-electric", "Yola Electric"), ("aba-electric", "Aba Power")]

# provider code shown to the customer -> (name, VTpass serviceID)
PROVIDERS = {
    "airtime": [(code, name, VT_NETWORK[code]) for code, name in NETWORKS],
    "data": [(code, name, VT_NETWORK[code] + "-data") for code, name in NETWORKS],
    "tv": [("dstv", "DStv", "dstv"), ("gotv", "GOtv", "gotv"), ("startimes", "StarTimes", "startimes")],
    # the biller app has no prepaid/postpaid choice, so each meter type is its own provider entry
    "electricity": [(f"{sid}:{kind}", f"{name} ({kind.title()})", sid)
                    for sid, name in DISCOS for kind in ("prepaid", "postpaid")],
    "education": [("waec", "WAEC result checker", "waec"), ("waec-registration", "WAEC registration", "waec-registration"),
                  ("jamb", "JAMB", "jamb")],
    "internet": [("spectranet", "Spectranet", "spectranet"), ("smile", "Smile", "smile-direct")],
}
VERIFIED = {"tv", "electricity"}                             # categories with a merchant-verify lookup
VERIFIED_SERVICES = {"smile-direct", "jamb"}                 # single services with one too

# --- VTpass answer codes ------------------------------------------------------------------------------------
# The purchase definitely did not happen. Anything not listed here and not "000" is treated as pending.
FAILED_CODES = {"010", "011", "012", "013", "014", "015", "016", "017", "018", "021", "022", "023", "024",
                "027", "028", "030", "031", "032", "034", "035", "087"}
AMOUNT_CODES = {"013", "014", "017", "031", "032"}
OUR_SIDE_CODES = {"018", "021", "022", "023", "024", "027", "028", "087"}   # wallet, keys, IP or whitelist: fix in VTpass
PENDING_CODES = {"099", "019"}                               # processing / likely duplicate: ask again with requery


class VTpassError(Exception):
    pass


def _cfg(name, default=""):
    return getattr(settings, name, default) or default


def _env():
    env = str(_cfg("VTPASS_ENV", "sandbox")).strip().lower()
    if env not in BASES:
        raise ImproperlyConfigured("VTPASS_ENV must be 'sandbox' or 'live'.")
    return env


def _disabled():
    return {s.strip() for s in str(_cfg("VTPASS_DISABLED", "")).split(",") if s.strip()}


def _money(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() and amount > 0 else None


def _num(amount):
    """JSON number for an amount: 500 not 500.00."""
    amount = Decimal(amount)
    return int(amount) if amount == amount.to_integral() else float(amount)


def _local_phone(value):
    """+2348012345678 -> 08012345678"""
    value = re.sub(r"\D", "", str(value or ""))
    if value.startswith("234") and len(value) == 13:
        return "0" + value[3:]
    return value


class VTpassProvider(BaseProvider):
    def __init__(self):
        self.env = _env()
        self.base = BASES[self.env]
        self.api_key = _cfg("VTPASS_API_KEY")
        self.public_key = _cfg("VTPASS_PUBLIC_KEY")
        self.secret_key = _cfg("VTPASS_SECRET_KEY")
        if not (self.api_key and self.public_key and self.secret_key):
            raise ImproperlyConfigured("VTPASS_API_KEY, VTPASS_PUBLIC_KEY and VTPASS_SECRET_KEY must be set.")

    # --- HTTP -----------------------------------------------------------------------------------------------
    def _call(self, method, path, body=None, timeout=30):
        """Returns the parsed JSON dict. Network errors and non-JSON answers RAISE (the caller keeps the order pending)."""
        if method == "GET":
            url = f"{self.base}/{path}" + ("?" + urllib.parse.urlencode(body) if body else "")
            headers = {"api-key": self.api_key, "public-key": self.public_key}
            data = None
        else:
            url, data = f"{self.base}/{path}", json.dumps(body or {}).encode()
            headers = {"api-key": self.api_key, "secret-key": self.secret_key, "Content-Type": "application/json"}
        headers.update({"Accept": "application/json", "User-Agent": "klosa-bank/1.0"})
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                text = response.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            log.error("VTpass HTTP %s on %s", e.code, path)
        try:
            parsed = json.loads(text)
        except ValueError:
            raise VTpassError(f"VTpass sent a non-JSON answer on {path}")
        if not isinstance(parsed, dict):
            raise VTpassError(f"VTpass sent an unexpected answer on {path}")
        return parsed

    # --- catalogue ------------------------------------------------------------------------------------------
    def _entries(self, category):
        gone = _disabled()
        return [(code, name, sid) for code, name, sid in PROVIDERS.get(category, []) if sid not in gone]

    def _service_id(self, category, provider_code):
        for code, _name, sid in PROVIDERS.get(category, []):
            if code == provider_code:
                return sid
        return None

    def _variations(self, service_id):
        key = f"vtpass:var:{self.env}:{service_id}"
        rows = cache.get(key)
        if rows is not None:
            return rows
        try:
            data = self._call("GET", "service-variations", {"serviceID": service_id}, timeout=15)
        except Exception:
            log.exception("VTpass plan list failed for %s", service_id)
            return []                                        # not cached: try again on the next page view
        content = data.get("content") or {}
        raw = content.get("variations") or content.get("varations") or []     # VTpass has spelled it both ways
        rows = []
        for v in raw if isinstance(raw, list) else []:
            price = _money(v.get("variation_amount"))
            code = str(v.get("variation_code") or "").strip()
            if price and code and len(code) <= 60:
                rows.append({"code": code, "name": str(v.get("name") or code)[:100], "price": price})
        rows.sort(key=lambda r: (r["price"], r["name"]))
        cache.set(key, rows, VARIATION_TTL if rows else 60)
        return rows

    def catalog(self, category):
        entries = self._entries(category)
        out = {"providers": [{"code": c, "name": n} for c, n, _ in entries], "products": {}}
        if category in ("data", "tv", "internet", "education"):
            for code, _name, sid in entries:
                out["products"][code] = self._variations(sid)
        return out

    def price_of(self, category, provider_code, product_code):
        sid = self._service_id(category, provider_code)
        if not sid or sid in _disabled():
            return None
        for row in self._variations(sid):
            if row["code"] == product_code:
                return row["price"]
        return None

    # --- customer lookup --------------------------------------------------------------------------------------
    def verify_customer(self, category, provider_code, product_code, customer_ref):
        sid = self._service_id(category, provider_code)
        if not sid or sid in _disabled():
            return None
        label = next((n for c, n, _ in PROVIDERS[category] if c == provider_code), sid)
        if category not in VERIFIED and sid not in VERIFIED_SERVICES:
            return label                                     # no lookup for this service: show the provider name
        body = {"billersCode": customer_ref, "serviceID": sid}
        if category == "electricity":
            body["type"] = provider_code.split(":")[1] if ":" in provider_code else "prepaid"
        elif sid == "jamb":
            body["type"] = product_code
        data = self._call("POST", "merchant-verify", body, timeout=20)
        content = data.get("content")
        if not isinstance(content, dict) or content.get("error"):
            return None
        name = str(content.get("Customer_Name") or content.get("Customer_name") or "").strip()
        return name.title()[:80] or None

    # --- buying -----------------------------------------------------------------------------------------------
    @staticmethod
    def request_id(order):
        """VTpass wants the Lagos date and time (YYYYMMDDHHMM) first. Built from the order, so it never changes."""
        return order.created_at.astimezone(LAGOS).strftime("%Y%m%d%H%M") + order.reference

    def _payload(self, order):
        category = order.category
        sid = self._service_id(category, order.provider_code)
        if not sid:
            raise VTpassError(f"Unknown provider {order.provider_code!r} for {category}")
        phone = _local_phone(getattr(order.account.user, "phone_number", ""))
        ref = order.customer_ref
        body = {"request_id": self.request_id(order), "serviceID": sid, "amount": _num(order.amount)}

        if category == "airtime":
            body["phone"] = _local_phone(ref)
        elif category == "data":
            body.update(billersCode=_local_phone(ref), variation_code=order.product_code, phone=_local_phone(ref))
        elif category == "tv":
            body.update(billersCode=ref, variation_code=order.product_code, phone=phone)
            if sid in ("dstv", "gotv"):
                body["subscription_type"] = "change"         # buy the chosen bouquet (not "renew")
        elif category == "electricity":
            body.update(billersCode=ref, phone=phone,
                        variation_code=order.provider_code.split(":")[1] if ":" in order.provider_code else "prepaid")
        elif category == "education":
            if sid == "jamb":
                body.update(billersCode=ref, variation_code=order.product_code, phone=phone)
            else:                                            # waec, waec-registration
                body.update(variation_code=order.product_code, quantity=1, phone=phone)
                if sid == "waec-registration":
                    body["billersCode"] = ref if re.fullmatch(r"0\d{10}", ref) else phone
        elif category == "internet":
            body.update(billersCode=ref, variation_code=order.product_code, phone=phone)
            if sid == "spectranet":
                body["quantity"] = 1
        else:
            raise VTpassError(f"VTpass does not handle {category}")
        return body

    def purchase(self, order):
        body = self._payload(order)
        data = self._call("POST", "pay", body, timeout=45)   # a timeout raises: the order stays 'processing'
        return self._result(data, order)

    def requery(self, order):
        data = self._call("POST", "requery", {"request_id": self.request_id(order)}, timeout=30)
        result = self._result(data, order)
        if result.status == "pending" and self._not_found(data) and order.submitted_at:
            from django.utils import timezone
            if timezone.now() - order.submitted_at > NOT_FOUND_GRACE:
                return Result("failed", message="The provider has no record of this purchase.")
        return result

    # --- reading VTpass answers ------------------------------------------------------------------------------
    @staticmethod
    def _tx(data):
        content = data.get("content")
        tx = content.get("transactions") if isinstance(content, dict) else None
        return tx if isinstance(tx, dict) else {}

    @staticmethod
    def _not_found(data):
        if VTpassProvider._tx(data).get("status"):
            return False
        text = str(data.get("response_description", "")).lower() + " " + json.dumps(data.get("content", ""))[:200].lower()
        return "not found" in text or "does not exist" in text or "no transaction" in text

    @staticmethod
    def _token(data):
        cards = data.get("cards")
        if isinstance(cards, list) and cards:
            parts = []
            for c in cards:
                if isinstance(c, dict):
                    parts.append(" ".join(f"{k} {v}" for k, v in c.items() if v))
            if parts:
                return "; ".join(parts)[:255]
        tx = VTpassProvider._tx(data)
        for source in (data, tx):
            for key in ("token", "Token", "purchased_code", "mainToken"):
                value = source.get(key)
                if value:
                    return str(value).strip()[:255]
        return ""

    def _result(self, data, order):
        code = str(data.get("code", "")).strip()
        tx = self._tx(data)
        status = str(tx.get("status", "")).strip().lower()
        ref = str(tx.get("transactionId") or "")[:100]

        if code == "000":
            if status == "delivered":
                return Result("success", provider_reference=ref, token=self._token(data))
            if status in ("failed", "reversed", "rejected"):
                return Result("failed", provider_reference=ref, message="The provider could not complete this purchase.")
            return Result("pending", provider_reference=ref)  # initiated / pending / processing
        if code in PENDING_CODES:
            return Result("pending", provider_reference=ref)
        if code in FAILED_CODES:
            if code in OUR_SIDE_CODES:
                log.error("VTpass code %s on %s: %s. Check the VTpass wallet, keys, IP and product whitelist.",
                          code, order.reference, data.get("response_description"))
                return Result("failed", message="This service is temporarily unavailable. Try again later.")
            if code in AMOUNT_CODES:
                return Result("failed", message="That amount is not allowed for this product.")
            return Result("failed", message="The provider could not complete this purchase.")
        log.warning("VTpass unrecognised code %r on %s: kept pending", code, order.reference)
        return Result("pending")
