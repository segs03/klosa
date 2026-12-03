"""Brevo SMS sender. Plugs into accounts.services.deliver_sms via SMS_BACKEND=accounts.sms_brevo.send

Needs prepaid SMS credits in Brevo and an API key with "Transactional SMS" = Read/write (or All).
Settings: BREVO_SMS_API_KEY (optional, falls back to BREVO_API_KEY), BREVO_SMS_SENDER, BREVO_SMS_DAILY_CAP.
"""
import json
import logging
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

log = logging.getLogger("sms")
API_URL = "https://api.brevo.com/v3/transactionalSMS/send"


def to_msisdn(phone):
    """Nigerian numbers in any common format -> 2348012345678 (digits only, country code first)."""
    d = re.sub(r"\D", "", str(phone or ""))
    if d.startswith("234") and len(d) == 13:
        return d
    if d.startswith("0") and len(d) == 11:
        return "234" + d[1:]
    if len(d) == 10:
        return "234" + d
    raise ValueError("Unusable phone number.")


def _config():
    key = getattr(settings, "BREVO_SMS_API_KEY", "") or getattr(settings, "BREVO_API_KEY", "")
    sender = (getattr(settings, "BREVO_SMS_SENDER", "klosa") or "klosa").strip()
    if not key:
        raise ImproperlyConfigured("BREVO_SMS_API_KEY (or BREVO_API_KEY) is not set.")
    if not re.fullmatch(r"[A-Za-z0-9]{3,11}", sender):
        raise ImproperlyConfigured("BREVO_SMS_SENDER must be 3 to 11 letters or digits, no spaces.")
    return key, sender


def _under_daily_cap():
    cap = int(getattr(settings, "BREVO_SMS_DAILY_CAP", 500))
    k = f"sms:brevo:{timezone.localdate()}"
    cache.add(k, 0, 90000)
    return cache.incr(k) <= cap


def send(phone, text):
    key, sender = _config()
    to = to_msisdn(phone)
    if not _under_daily_cap():
        log.error("Brevo daily SMS cap reached; message not sent.")
        raise RuntimeError("Daily SMS cap reached.")

    body = {"sender": sender, "recipient": to, "content": text, "type": "transactional"}
    request = Request(API_URL, data=json.dumps(body).encode(), method="POST", headers={
        "api-key": key, "Content-Type": "application/json",
        "Accept": "application/json", "User-Agent": "klosa-bank/1.0"})
    try:
        with urlopen(request, timeout=10) as response:
            raw = response.read()
    except HTTPError as e:
        log.error("Brevo rejected an SMS (HTTP %s): %s", e.code, e.read()[:300].decode("utf-8", "replace"))
        raise                                       # 401/403 = key lacks SMS permission, 400 = sender/credits
    except URLError as e:
        log.error("Brevo could not be reached: %s", e.reason)
        raise

    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return data.get("messageId") or data.get("reference")      # a 2xx means Brevo accepted it
