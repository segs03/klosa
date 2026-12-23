import io
import json
from unittest import mock
from urllib.error import HTTPError, URLError

from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from accounts import services, sms_kudi as t

URLOPEN = "accounts.sms_kudi.urlopen"
LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CFG = dict(CACHES=LOCMEM, KUDISMS_API_KEY="KUDIsecrettoken", KUDISMS_SENDER_ID="Klosa", KUDISMS_DAILY_CAP=500)


def ok(data="2348012345678|fd2913aa-4db0-24ec-8fc7-f46cd397153c", code="000"):
    r = mock.MagicMock()
    r.__enter__.return_value = r
    r.read.return_value = json.dumps({"status": "success" if code == "000" else "error", "error_code": code,
                                      "cost": "3.50", "data": data, "msg": "Message received Successfully",
                                      "balance": "102,954.20"}).encode()
    return r


def posted(u):
    req = u.call_args[0][0]
    return req, json.loads(req.data)


@override_settings(**CFG)
class SendTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_posts_the_expected_corporate_request(self):
        with mock.patch(URLOPEN, return_value=ok()) as u:
            self.assertEqual(t.send("08012345678", "Klosa code: 123456"), "fd2913aa-4db0-24ec-8fc7-f46cd397153c")
        req, body = posted(u)
        self.assertEqual(req.full_url, "https://my.kudisms.net/api/corporate")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertEqual(body, {"token": "KUDIsecrettoken", "senderID": "Klosa",
                                "recipients": "2348012345678", "message": "Klosa code: 123456"})

    @override_settings(KUDISMS_ROUTE="sms")
    def test_promotional_route_adds_the_gateway(self):
        with mock.patch(URLOPEN, return_value=ok(data=["2348012345678|abc-1"])) as u:
            self.assertEqual(t.send("08012345678", "hi"), "abc-1")        # the bulk route answers with a list
        req, body = posted(u)
        self.assertEqual(req.full_url, "https://my.kudisms.net/api/sms")
        self.assertEqual(body["gateway"], "2")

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
        body = b'{"status":"error","error_code":"100","msg":"Token provided is invalid."}'
        err = HTTPError("https://x", 401, "no", {}, io.BytesIO(body))
        with mock.patch(URLOPEN, side_effect=err):
            with self.assertLogs("sms", "ERROR") as logs:
                with self.assertRaises(HTTPError):
                    t.send("08012345678", "Klosa code: 654321")
        text = "\n".join(logs.output)
        self.assertIn("code 100", text)
        for secret in ("KUDIsecrettoken", "654321", "08012345678", "2348012345678"):
            self.assertNotIn(secret, text)

    def test_error_code_in_a_200_reply_is_a_failure(self):
        for code in ("100", "105", "106", "109", "188", "300"):
            with mock.patch(URLOPEN, return_value=ok(code=code)):
                with self.assertLogs("sms", "ERROR") as logs:
                    with self.assertRaises(RuntimeError) as cm:
                        t.send("08012345678", "Klosa code: 654321")
            self.assertIn(code, str(cm.exception))
            text = "\n".join(logs.output)
            for secret in ("KUDIsecrettoken", "654321", "2348012345678"):
                self.assertNotIn(secret, text)

    def test_low_credit_says_so_in_the_log(self):
        with mock.patch(URLOPEN, return_value=ok(code="109")):
            with self.assertLogs("sms", "ERROR") as logs:
                with self.assertRaises(RuntimeError):
                    t.send("08012345678", "x")
        self.assertIn("top up", "\n".join(logs.output))

    def test_unreadable_reply_is_a_failure(self):
        for junk in (b"<html>gateway error</html>", b"{}", b"[]"):
            r = ok()
            r.read.return_value = junk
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
        for bad in (dict(KUDISMS_API_KEY=""), dict(KUDISMS_SENDER_ID=""), dict(KUDISMS_SENDER_ID="TooLongSenderID"),
                    dict(KUDISMS_ROUTE="voice")):
            with override_settings(**bad), mock.patch(URLOPEN) as u:
                with self.assertRaises(ImproperlyConfigured):
                    t.send("08012345678", "x")
            u.assert_not_called()

    @override_settings(KUDISMS_DAILY_CAP=2)
    def test_daily_cap(self):
        with mock.patch(URLOPEN, return_value=ok()) as u:
            t.send("08012345678", "1")
            t.send("08012345679", "2")
            with self.assertLogs("sms", "ERROR"):
                with self.assertRaises(RuntimeError):
                    t.send("08012345670", "3")
        self.assertEqual(u.call_count, 2)

    def test_plugs_into_deliver_sms(self):
        with override_settings(SMS_BACKEND="accounts.sms_kudi.send"), mock.patch(URLOPEN, return_value=ok()) as u:
            services.deliver_sms("08012345678", "Klosa Bank code: 111111")
        self.assertEqual(posted(u)[1]["message"], "Klosa Bank code: 111111")

    def test_falls_back_to_the_next_provider_when_kudi_fails(self):
        backup = mock.Mock()
        with override_settings(SMS_BACKEND="accounts.sms_kudi.send,accounts.sms_termii.send"), \
                mock.patch(URLOPEN, return_value=ok(code="109")), \
                mock.patch("accounts.sms_termii.send", backup), self.assertLogs("sms", "ERROR"):
            services.deliver_sms("08012345678", "Klosa Bank code: 222222")
        backup.assert_called_once_with("08012345678", "Klosa Bank code: 222222")

    def test_the_fallback_is_not_used_when_kudi_succeeds(self):
        backup = mock.Mock()
        with override_settings(SMS_BACKEND="accounts.sms_kudi.send,accounts.sms_termii.send"), \
                mock.patch(URLOPEN, return_value=ok()) as u, mock.patch("accounts.sms_termii.send", backup):
            services.deliver_sms("08012345678", "Klosa Bank code: 333333")
        u.assert_called_once()
        backup.assert_not_called()
