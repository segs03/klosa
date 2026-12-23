"""Which SMS providers the server uses, and in what order.

settings.py builds SMS_BACKEND once at start-up, so each case starts a fresh Python process with a chosen
environment and reads back what settings.py decided.
"""
import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase

KUDI = "accounts.sms_kudi.send"
TERMII = "accounts.sms_termii.send"
OWN_SETTINGS = ("SMS_BACKEND", "KUDISMS_API_KEY", "KUDISMS_SENDER_ID", "TERMII_API_KEY")
BOTH = dict(KUDISMS_API_KEY="k", KUDISMS_SENDER_ID="Klosa", TERMII_API_KEY="t")


def chain(**env):
    # settings.py fills any variable that is missing from the developer's own .env file, so a variable must be
    # set to an explicit blank here, not removed, or a real key or switch in .env would leak into the result.
    clean = dict(os.environ)
    clean.update({name: "" for name in OWN_SETTINGS}, KUDISMS_ENABLED="true")
    clean.update(env, DJANGO_DEBUG="1")
    run = subprocess.run([sys.executable, "-c", "import bank.settings as s; print(s.SMS_BACKEND)"],
                         cwd=str(settings.BASE_DIR), env=clean, capture_output=True, text=True, timeout=90)
    assert run.returncode == 0, "settings failed to load:\n" + run.stderr[-1500:]
    return run.stdout.strip().splitlines()[-1]


class SmsChainTests(SimpleTestCase):
    def test_kudi_first_and_termii_as_the_fallback(self):
        self.assertEqual(chain(**BOTH), f"{KUDI},{TERMII}")

    def test_termii_alone_when_kudi_is_switched_off(self):
        self.assertEqual(chain(KUDISMS_ENABLED="false", **BOTH), TERMII)

    def test_termii_alone_when_kudi_is_missing_its_sender_id(self):
        self.assertEqual(chain(KUDISMS_API_KEY="k", TERMII_API_KEY="t"), TERMII)

    def test_kudi_alone_when_termii_has_no_key(self):
        self.assertEqual(chain(KUDISMS_API_KEY="k", KUDISMS_SENDER_ID="Klosa"), KUDI)

    def test_console_when_nothing_is_configured(self):
        self.assertEqual(chain(), "console")

    def test_old_infobip_and_brevo_values_on_the_server_are_ignored(self):
        self.assertEqual(chain(SMS_BACKEND="accounts.sms_infobip.send,accounts.sms_brevo.send", **BOTH),
                         f"{KUDI},{TERMII}")

    def test_a_retired_provider_is_dropped_from_a_longer_list(self):
        self.assertEqual(chain(SMS_BACKEND=f"accounts.sms_infobip.send, {TERMII}", **BOTH), TERMII)

    def test_a_retired_provider_alone_never_leaves_the_server_with_no_sms(self):
        self.assertEqual(chain(SMS_BACKEND="accounts.sms_brevo.send", **BOTH), f"{KUDI},{TERMII}")

    def test_an_order_chosen_on_purpose_is_respected(self):
        self.assertEqual(chain(SMS_BACKEND=f"{TERMII},{KUDI}", **BOTH), f"{TERMII},{KUDI}")

    def test_an_empty_value_on_the_server_falls_back_to_the_default(self):
        self.assertEqual(chain(SMS_BACKEND="", **BOTH), f"{KUDI},{TERMII}")
