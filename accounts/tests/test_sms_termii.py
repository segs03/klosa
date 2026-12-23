import io
import json
from unittest import mock
from urllib.error import HTTPError, URLError

from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from accounts import services, sms_termii as t

URLOPEN = "accounts.sms_termii.urlopen"
KUDI_URLOPEN = "accounts.sms_kudi.urlopen"
LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CFG = dict(CACHES=LOCMEM, TERMII_API_KEY="TLsecretkey", TERMII_SENDER_ID="N-Alert",
           TERMII_CHANNEL="dnd", TERMII_DAILY_CAP=500, TERMII_BASE_URL="https://api.ng.termii.com",
           KUDISMS_API_KEY="KUDIsecrettoken", KUDISMS_SENDER_ID="Klosa", KUDISMS_DAILY_CAP=500)
BOTH = "accounts.sms_kudi.send,accounts.sms_termii.send"       # Kudi first, Termii behind it


def ok(body=None):
    r = mock.MagicMock()
    r.__enter__.return_value = r
    r.read.return_value = json.dumps(body if body is not None else {
        "message_id": "9122821270554876574", "message": "Successfully Sent",
        "balance": 9, "user": "Klosa"}).encode()
    return r


def kudi_ok():
    r = mock.MagicMock()
    r.__enter__.return_value = r
    r.read.return_value = json.dumps({"status": "success", "error_code": "000",
                                      "data": "2348012345678|kudi-1"}).encode()
    return r


def kudi_err(code="109"):
    r = mock.MagicMock()
    r.__enter__.return_value = r
    r.read.return_value = json.dumps({"status": "error", "error_code": code, "data": ""}).encode()
    return r


def posted(u):
    req = u.call_args[0][0]
    return req, json.loads(req.data)


@override_settings(**CFG)
class SendTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_posts_the_expected_dnd_request(self):
        with mock.patch(URLOPEN, return_value=ok()) as u:
            self.assertEqual(t.send("08012345678", "Klosa code: 123456"), "9122821270554876574")
        req, body = posted(u)
        self.assertEqual(req.full_url, "https://api.ng.termii.com/api/sms/send")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertEqual(body, {"api_key": "TLsecretkey", "to": "2348012345678", "from": "N-Alert",
                                "sms": "Klosa code: 123456", "type": "plain", "channel": "dnd"})

    @override_settings(TERMII_CHANNEL="generic", TERMII_BASE_URL="https://v3.api.termii.com/")
    def test_generic_channel_and_custom_base_url(self):
        with mock.patch(URLOPEN, return_value=ok()) as u:
            t.send("08012345678", "hi")
        req, body = posted(u)
        self.assertEqual(req.full_url, "https://v3.api.termii.com/api/sms/send")
        self.assertEqual(body["channel"], "generic")

    def test_legacy_code_ok_reply_without_message_id_is_accepted(self):
        with mock.patch(URLOPEN, return_value=ok({"code": "ok", "message": "Successfully Sent"})):
            self.assertIsNone(t.send("08012345678", "x"))

    def test_phone_formats(self):
        for given, want in [("08012345678", "2348012345678"), ("+2348012345678", "2348012345678"),
                            ("8012345678", "2348012345678"), ("0801 234 5678", "2348012345678")]:
            self.assertEqual(t.to_msisdn(given), want)

    def test_unusable_numbers_never_reach_the_network(self):
        for bad in ("", None, "abc", "123", "0801", "1" * 20):
            with mock.patch(URLOPEN) as u:
                with self.assertRaises(ValueError):
                    t.send(bad, "x")
            u.assert_not_called()

    def test_http_error_logs_without_secrets(self):
        body = b'{"message":"ApiKey TLsecretkey not found for 2348012345678: Klosa code: 654321"}'
        err = HTTPError("https://x", 401, "no", {}, io.BytesIO(body))
        with mock.patch(URLOPEN, side_effect=err):
            with self.assertLogs("sms", "ERROR") as logs:
                with self.assertRaises(HTTPError):
                    t.send("08012345678", "Klosa code: 654321")
        text = "\n".join(logs.output)
        self.assertIn("HTTP 401", text)
        for secret in ("TLsecretkey", "654321", "08012345678", "2348012345678"):
            self.assertNotIn(secret, text)

    def test_http_error_with_html_body_still_raises_and_logs(self):
        err = HTTPError("https://x", 502, "bad gateway", {}, io.BytesIO(b"<html>bad</html>"))
        with mock.patch(URLOPEN, side_effect=err):
            with self.assertLogs("sms", "ERROR"):
                with self.assertRaises(HTTPError):
                    t.send("08012345678", "x")

    def test_reply_without_message_id_is_a_failure(self):
        for junk in ({"message": "Insufficient balance"}, {}, {"code": "error"}):
            with mock.patch(URLOPEN, return_value=ok(junk)):
                with self.assertLogs("sms", "ERROR"):
                    with self.assertRaises(RuntimeError):
                        t.send("08012345678", "x")

    def test_unreadable_reply_is_a_failure(self):
        for raw in (b"<html>gateway error</html>", b"[]", b"null"):
            r = ok()
            r.read.return_value = raw
            with mock.patch(URLOPEN, return_value=r):
                with self.assertLogs("sms", "ERROR"):
                    with self.assertRaises(RuntimeError):
                        t.send("08012345678", "x")

    def test_network_failure_raises(self):
        with mock.patch(URLOPEN, side_effect=URLError("no route")):
            with self.assertLogs("sms", "ERROR"):
                with self.assertRaises(URLError):
                    t.send("08012345678", "x")

    def test_missing_or_bad_settings_fail_loudly_before_any_request(self):
        for bad in (dict(TERMII_API_KEY=""), dict(TERMII_SENDER_ID="ab"),
                    dict(TERMII_SENDER_ID="WayTooLongSender"), dict(TERMII_CHANNEL="voice")):
            with override_settings(**bad), mock.patch(URLOPEN) as u:
                with self.assertRaises(ImproperlyConfigured):
                    t.send("08012345678", "x")
            u.assert_not_called()

    @override_settings(TERMII_DAILY_CAP=2)
    def test_daily_cap(self):
        with mock.patch(URLOPEN, return_value=ok()) as u:
            t.send("08012345678", "1")
            t.send("08012345679", "2")
            with self.assertLogs("sms", "ERROR"):
                with self.assertRaises(RuntimeError):
                    t.send("08012345670", "3")
        self.assertEqual(u.call_count, 2)


@override_settings(**CFG)
class FailoverTests(SimpleTestCase):
    """The chain is Kudi first (it shows the Klosa sender ID), with Termii only when Kudi fails."""

    def setUp(self):
        cache.clear()

    def test_plugs_into_deliver_sms(self):
        with override_settings(SMS_BACKEND="accounts.sms_termii.send"), \
                mock.patch(URLOPEN, return_value=ok()) as u:
            services.deliver_sms("08012345678", "Klosa Bank code: 111111")
        self.assertEqual(posted(u)[1]["sms"], "Klosa Bank code: 111111")

    def test_kudi_does_the_work_and_termii_stays_idle(self):
        with override_settings(SMS_BACKEND=BOTH), mock.patch(KUDI_URLOPEN, return_value=kudi_ok()) as ku, \
                mock.patch(URLOPEN) as tu:
            services.deliver_sms("08012345678", "Klosa Bank code: 222222")
        ku.assert_called_once()
        tu.assert_not_called()

    def test_termii_takes_over_when_kudi_fails(self):
        with override_settings(SMS_BACKEND=BOTH), \
                mock.patch(KUDI_URLOPEN, return_value=kudi_err("109")), \
                mock.patch(URLOPEN, return_value=ok()) as tu, self.assertLogs("sms", "ERROR"):
            services.deliver_sms("08012345678", "Klosa Bank code: 333333")
        self.assertEqual(posted(tu)[1]["sms"], "Klosa Bank code: 333333")

    def test_termii_takes_over_when_kudi_is_unreachable(self):
        with override_settings(SMS_BACKEND=BOTH), mock.patch(KUDI_URLOPEN, side_effect=URLError("down")), \
                mock.patch(URLOPEN, return_value=ok()) as tu, self.assertLogs("sms", "ERROR"):
            services.deliver_sms("08012345678", "Klosa Bank code: 444444")
        tu.assert_called_once()

    def test_termii_takes_over_when_kudi_hits_its_daily_cap(self):
        with override_settings(SMS_BACKEND=BOTH, KUDISMS_DAILY_CAP=1), \
                mock.patch(KUDI_URLOPEN, return_value=kudi_ok()) as ku, \
                mock.patch(URLOPEN, return_value=ok()) as tu, self.assertLogs("sms", "ERROR"):
            services.deliver_sms("08012345678", "one")
            services.deliver_sms("08012345679", "two")
        self.assertEqual(ku.call_count, 1)
        self.assertEqual(tu.call_count, 1)

    def test_termii_alone_still_sends_when_kudi_is_switched_off(self):
        with override_settings(SMS_BACKEND="accounts.sms_termii.send"), \
                mock.patch(KUDI_URLOPEN) as ku, mock.patch(URLOPEN, return_value=ok()) as tu:
            services.deliver_sms("08012345678", "Klosa Bank code: 555555")
        ku.assert_not_called()
        tu.assert_called_once()
