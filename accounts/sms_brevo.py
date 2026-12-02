"""Send one SMS through Brevo (https://developers.brevo.com/reference/sendtransactionalsms), over HTTPS.

Put this at  accounts/sms_brevo.py.   It uses the same BREVO_API_KEY as the email backend.
Needs SMS credits in the Brevo account and a sender name (BREVO_SMS_SENDER, up to 11 letters or digits).

Use it as the only backend:      SMS_BACKEND = "accounts.sms_brevo.send"
or as the fallback for Infobip:  SMS_BACKEND = "<your infobip function>,accounts.sms_brevo.send"
"""
import json
import logging
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

log = logging.getLogger("sms")
API_URL = "https://api.brevo.com/v3/transactionalSMS/sms"


def _recipient(phone):
    """+234 801 234 5678 or 08012345678 -> 2348012345678 (international, no plus sign)."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("0") and len(digits) == 11:
        digits = "234" + digits[1:]
    if not 10 <= len(digits) <= 15:
        raise ValueError("Invalid phone number.")
    return digits


def _sender():
    sender = re.sub(r"[^A-Za-z0-9]", "", str(getattr(settings, "BREVO_SMS_SENDER", "") or "Klosa"))
    return sender[:11] or "Klosa"


def send(phone, text):
    key = getattr(settings, "BREVO_API_KEY", "")
    if not key:
        raise ImproperlyConfigured("BREVO_API_KEY is not set.")
    payload = {"sender": _sender(), "recipient": _recipient(phone), "content": str(text), "type": "transactional"}
    request = Request(API_URL, data=json.dumps(payload).encode(), method="POST", headers={
        "api-key": key, "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "klosa-bank/1.0"})
    timeout = int(getattr(settings, "SMS_TIMEOUT", 10) or 10)
    try:
        with urlopen(request, timeout=timeout) as response:
            response.read()
    except HTTPError as e:
        body = e.read()[:300].decode("utf-8", "replace")
        log.error("Brevo rejected an SMS (HTTP %s): %s", e.code, body)      # e.g. no credits, sender not allowed
        raise
    except URLError as e:
        log.error("Brevo SMS could not be reached: %s", e.reason)
        raise
