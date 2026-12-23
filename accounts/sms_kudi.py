"""KudiSMS sender. Plugs into accounts.services.deliver_sms via SMS_BACKEND=accounts.sms_kudi.send

Uses the current KudiSMS API (https://my.kudisms.net/api, token in the request body).

Settings (or environment variables read into settings):
  KUDISMS_API_KEY      your API token, from the KudiSMS dashboard             (required)
  KUDISMS_SENDER_ID    an APPROVED sender ID, 11 characters or fewer          (required)
  KUDISMS_ROUTE        "corporate" (default): OTPs, alerts and notifications, needs an approved Corporate
                       Sender ID, and reaches DND numbers.
                       "sms": the promotional route, needs an approved Promotional Sender ID.
  KUDISMS_GATEWAY      only for route "sms": "2" (default) refunds the charge for DND numbers, which then
                       do not receive the message. Do not use the promotional route for login codes.
  KUDISMS_DAILY_CAP    most messages per day through this module (default 500)
  KUDISMS_BASE_URL     default https://my.kudisms.net/api

Kudi first, Termii as the fallback:  SMS_BACKEND = "accounts.sms_kudi.send,accounts.sms_termii.send"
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
BASE_URL = "https://my.kudisms.net/api"
ROUTES = {"corporate", "sms"}

# KudiSMS error_code values (https://www.kudisms.net/docs/errors) with what to do about them.
# Only these fixed texts are logged, never the provider's free text, the number or the message.
ERRORS = {
    "009": "too many SMS pages in one message",
    "100": "the API token is invalid",
    "101": "the KudiSMS account is deactivated",
    "103": "the gateway does not exist",
    "104": "the message contains a blocked keyword",
    "105": "the sender ID is blocked",
    "106": "the sender ID does not exist",
    "107": "the phone number was rejected",
    "109": "not enough KudiSMS credit, top up the account",
    "111": "only an approved promotional sender ID is allowed on this route",
    "114": "no package is attached to this service",
    "185": "no route is attached to this package",
    "187": "the request could not be processed",
    "188": "the sender ID is not approved yet",
    "300": "a required parameter is missing",
    "401": "the request could not be completed",
}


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
    key = (getattr(settings, "KUDISMS_API_KEY", "") or "").strip()
    sender = (getattr(settings, "KUDISMS_SENDER_ID", "") or "").strip()
    route = (getattr(settings, "KUDISMS_ROUTE", "corporate") or "corporate").strip().lower()
    base = (getattr(settings, "KUDISMS_BASE_URL", "") or BASE_URL).rstrip("/")
    if not key:
        raise ImproperlyConfigured("KUDISMS_API_KEY is not set.")
    if not sender:
        raise ImproperlyConfigured("KUDISMS_SENDER_ID is not set.")
    if len(sender) > 11:
        raise ImproperlyConfigured("KUDISMS_SENDER_ID must be 11 characters or fewer.")
    if route not in ROUTES:
        raise ImproperlyConfigured('KUDISMS_ROUTE must be "corporate" or "sms".')
    return key, sender, route, base


def _under_daily_cap():
    cap = int(getattr(settings, "KUDISMS_DAILY_CAP", 500))
    k = f"sms:kudi:{timezone.localdate()}"
    cache.add(k, 0, 90000)
    return cache.incr(k) <= cap


def _code_of(raw):
    """error_code from a reply body, or '' when the body is not the JSON KudiSMS normally sends."""
    try:
        return str(json.loads(raw).get("error_code", "")).strip()
    except (ValueError, AttributeError, TypeError):
        return ""


def _message_id(data):
    """'234703xxxxx|fd2913aa-...' (a string, or a one-item list on the bulk route) -> 'fd2913aa-...'"""
    if isinstance(data, list):
        data = data[0] if data else ""
    text = str(data or "")
    return text.split("|", 1)[1] if "|" in text else (text or None)


def send(phone, text):
    key, sender, route, base = _config()
    to = to_msisdn(phone)
    if not _under_daily_cap():
        log.error("KudiSMS daily SMS cap reached; message not sent.")
        raise RuntimeError("Daily SMS cap reached.")

    body = {"token": key, "senderID": sender, "recipients": to, "message": text}
    if route == "sms":
        body["gateway"] = str(getattr(settings, "KUDISMS_GATEWAY", "2") or "2")
    request = Request(f"{base}/{route}", data=json.dumps(body).encode(), method="POST",
                      headers={"Content-Type": "application/json", "Accept": "application/json",
                               "User-Agent": "klosa-bank/1.0"})
    try:
        with urlopen(request, timeout=10) as response:
            raw = response.read()
    except HTTPError as e:
        code = _code_of(e.read()[:500])
        log.error("KudiSMS rejected an SMS (HTTP %s, code %s): %s", e.code, code or "?",
                  ERRORS.get(code, "see the KudiSMS error codes"))
        raise
    except URLError as e:
        log.error("KudiSMS could not be reached: %s", e.reason)
        raise

    try:
        reply = json.loads(raw)
        code = str(reply["error_code"]).strip()
    except (ValueError, KeyError, TypeError):
        log.error("KudiSMS sent an unreadable reply.")
        raise RuntimeError("Unreadable KudiSMS reply.")
    if code != "000":                                  # 000 is the only success code
        log.error("KudiSMS did not accept the SMS (code %s): %s", code, ERRORS.get(code, "see the KudiSMS error codes"))
        raise RuntimeError(f"KudiSMS did not accept the SMS (code {code}).")
    return _message_id(reply.get("data"))
