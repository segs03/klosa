"""Django email backend for Brevo (https://brevo.com), over HTTPS.

Same idea as resend_backend.py: Render blocks outbound SMTP on free instances, while HTTPS always works.
Every send_mail() / EmailMessage in the project goes through this once EMAIL_BACKEND points at it.
No extra package needed.

Needs: BREVO_API_KEY (API key with "Transactional email" = All) and a sender on a domain that is
authenticated in Brevo, e.g. DEFAULT_FROM_EMAIL = "Klosa Bank <no-reply@eklosa.com>".
"""
import json
import logging
from email.utils import parseaddr
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail.backends.base import BaseEmailBackend

log = logging.getLogger("email")
API_URL = "https://api.brevo.com/v3/smtp/email"


def _person(value):
    """'Klosa Bank <no-reply@eklosa.com>' -> {'name': 'Klosa Bank', 'email': 'no-reply@eklosa.com'}"""
    name, address = parseaddr(str(value or ""))
    if not address:
        raise ValueError(f"Invalid email address: {value!r}")
    person = {"email": address}
    if name:
        person["name"] = name
    return person


class BrevoBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.key = getattr(settings, "BREVO_API_KEY", "")
        if not self.key:
            raise ImproperlyConfigured("BREVO_API_KEY is not set.")
        self.timeout = int(getattr(settings, "EMAIL_TIMEOUT", 10) or 10)

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            try:
                self._post(self._payload(message))
                sent += 1
            except Exception:
                if not self.fail_silently:
                    raise
        return sent

    @staticmethod
    def _payload(m):
        if m.attachments:
            raise ValueError("Attachments are not supported by the Brevo backend.")   # never drop one silently
        if not (m.to or m.bcc):
            raise ValueError("The email has no recipients.")
        payload = {
            "sender": _person(m.from_email),
            "to": [_person(a) for a in (m.to or m.bcc)],
            "subject": m.subject,
        }
        if m.to and m.bcc:
            payload["bcc"] = [_person(a) for a in m.bcc]
        if m.cc:
            payload["cc"] = [_person(a) for a in m.cc]
        if m.reply_to:
            payload["replyTo"] = _person(m.reply_to[0])          # Brevo accepts one reply-to address
        html = next((body for body, kind in getattr(m, "alternatives", []) if kind == "text/html"), None)
        if m.content_subtype == "html":
            payload["htmlContent"] = m.body
        else:
            payload["textContent"] = m.body
            if html:
                payload["htmlContent"] = html
        return payload

    def _post(self, payload):
        request = Request(API_URL, data=json.dumps(payload).encode(), method="POST", headers={
            "api-key": self.key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "klosa-bank/1.0",
        })
        try:
            with urlopen(request, timeout=self.timeout) as response:
                response.read()
        except HTTPError as e:
            body = e.read()[:300].decode("utf-8", "replace")
            log.error("Brevo rejected an email (HTTP %s): %s", e.code, body)     # e.g. sender not verified, bad key
            raise
        except URLError as e:
            log.error("Brevo could not be reached: %s", e.reason)
            raise
