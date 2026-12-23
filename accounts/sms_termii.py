"""Termii SMS sender. Plugs into accounts.services.deliver_sms via SMS_BACKEND=accounts.sms_termii.send

Settings (or environment variables read into settings):
  TERMII_API_KEY     your API key, from the Termii dashboard                          (required)
  TERMII_SENDER_ID   sender ID, 3 to 11 characters. Default "N-Alert", Termii's shared DND-route sender.
                     A custom ID only works once Termii has approved it for your account.
  TERMII_CHANNEL     "dnd" (default): OTPs and alerts, delivered even to numbers on Do-Not-Disturb.
                     "generic": promotional route, DND numbers are NOT reached. Not for login codes.
  TERMII_BASE_URL    default https://api.ng.termii.com. Use the base URL shown on your Termii dashboard
                     if it differs.
  TERMII_DAILY_CAP   most messages per day through this module (default 500)

Termii is the fallback behind KudiSMS:
  SMS_BACKEND = "accounts.sms_kudi.send,accounts.sms_termii.send"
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
BASE_URL = "https://api.ng.termii.com"
CHANNELS = {"dnd", "generic"}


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
    key = (getattr(settings, "TERMII_API_KEY", "") or "").strip()
    sender = (getattr(settings, "TERMII_SENDER_ID", "N-Alert") or "N-Alert").strip()
    channel = (getattr(settings, "TERMII_CHANNEL", "dnd") or "dnd").strip().lower()
    base = (getattr(settings, "TERMII_BASE_URL", "") or BASE_URL).rstrip("/")
    if not key:
        raise ImproperlyConfigured("TERMII_API_KEY is not set.")
    if not 3 <= len(sender) <= 11:
        raise ImproperlyConfigured("TERMII_SENDER_ID must be 3 to 11 characters.")
    if channel not in CHANNELS:
        raise ImproperlyConfigured('TERMII_CHANNEL must be "dnd" or "generic".')
    return key, sender, channel, base


def _under_daily_cap():
    cap = int(getattr(settings, "TERMII_DAILY_CAP", 500))
    k = f"sms:termii:{timezone.localdate()}"
    cache.add(k, 0, 90000)
    return cache.incr(k) <= cap


def _reason(raw, *secrets):
    """Termii's own error text, shortened, with the key, number and message stripped out of it."""
    try:
        text = str(json.loads(raw).get("message", "")).strip()
    except (ValueError, AttributeError, TypeError):
        return "unreadable error body"
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text[:120] or "no reason given"


def send(phone, text):
    key, sender, channel, base = _config()
    to = to_msisdn(phone)
    if not _under_daily_cap():
        log.error("Termii daily SMS cap reached; message not sent.")
        raise RuntimeError("Daily SMS cap reached.")

    body = {"api_key": key, "to": to, "from": sender, "sms": text, "type": "plain", "channel": channel}
    request = Request(f"{base}/api/sms/send", data=json.dumps(body).encode(), method="POST",
                      headers={"Content-Type": "application/json", "Accept": "application/json",
                               "User-Agent": "klosa-bank/1.0"})
    try:
        with urlopen(request, timeout=10) as response:
            raw = response.read()
    except HTTPError as e:
        log.error("Termii rejected an SMS (HTTP %s): %s", e.code, _reason(e.read()[:500], key, to, text))
        raise
    except URLError as e:
        log.error("Termii could not be reached: %s", e.reason)
        raise

    try:
        reply = json.loads(raw)
        ok = bool(reply.get("message_id")) or str(reply.get("code", "")).lower() == "ok"
    except (ValueError, AttributeError, TypeError):
        log.error("Termii sent an unreadable reply.")
        raise RuntimeError("Unreadable Termii reply.")
    if not ok:                                         # a 200 without a message_id is not an accepted SMS
        log.error("Termii did not accept the SMS: %s", _reason(raw, key, to, text))
        raise RuntimeError("Termii did not accept the SMS.")
    return str(reply["message_id"]) if reply.get("message_id") else None
