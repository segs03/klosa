"""Tests for biller/providers/vtpass.py.  Put this file at  biller/tests/test_vtpass.py
(if biller has a tests.py instead of a tests/ folder, paste the classes into it).

No database and no network: VTpass's answers are faked by replacing VTpassProvider._call,
and one class runs a tiny local HTTP server to test the real request code.
Run:  python manage.py test biller.tests.test_vtpass
"""
import json
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings
from django.utils import timezone as dj_timezone

from biller.providers import vtpass
from biller.providers.vtpass import VTpassError, VTpassProvider

KEYS = dict(VTPASS_ENV="sandbox", VTPASS_API_KEY="AK", VTPASS_PUBLIC_KEY="PK", VTPASS_SECRET_KEY="SK",
            VTPASS_DISABLED="")


class FakeCache:
    def __init__(self):
        self.d = {}

    def get(self, key):
        return self.d.get(key)

    def set(self, key, value, timeout=None):
        self.d[key] = value


class User:
    phone_number = "+2348012345678"


class Account:
    user = User()


class Order:
    """Just the fields the provider reads. No database needed."""
    def __init__(self, **kw):
        self.account = Account()
        self.category, self.provider_code, self.product_code = "data", "mtn", "mtn-1gb"
        self.customer_ref, self.amount = "08099999999", Decimal("500.00")
        self.reference, self.submitted_at = "BP0123456789", None
        self.created_at = datetime(2026, 12, 2, 18, 5, tzinfo=timezone.utc)      # 19:05 in Lagos
        self.__dict__.update(kw)


def delivered(**extra):
    return {"code": "000", "content": {"transactions": {"status": "delivered", "transactionId": "TX1"}}, **extra}


@override_settings(**KEYS)
class ProviderTestCase(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.object(vtpass, "cache", FakeCache())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.p = VTpassProvider()
        self.answers = {}                                   # path -> dict (or a callable)
        self.sent = []                                      # (method, path, body)

        def fake_call(method, path, body=None, timeout=30):
            self.sent.append((method, path, body))
            answer = self.answers.get(path, {})
            return answer(body) if callable(answer) else answer
        self.p._call = fake_call

    def last_body(self):
        return self.sent[-1][2]


class SetupTests(SimpleTestCase):
    @override_settings(**{**KEYS, "VTPASS_SECRET_KEY": ""})
    def test_missing_key_is_refused(self):
        with self.assertRaises(ImproperlyConfigured):
            VTpassProvider()

    @override_settings(**{**KEYS, "VTPASS_ENV": "prod"})
    def test_unknown_environment_is_refused(self):
        with self.assertRaises(ImproperlyConfigured):
            VTpassProvider()

    @override_settings(**KEYS)
    def test_sandbox_is_the_sandbox_host_and_live_is_the_live_host(self):
        self.assertIn("sandbox.vtpass.com", VTpassProvider().base)
        with override_settings(VTPASS_ENV="live"):
            self.assertEqual(VTpassProvider().base, "https://vtpass.com/api")


class RequestIdTests(ProviderTestCase):
    def test_id_is_lagos_time_then_the_order_reference(self):
        self.assertEqual(self.p.request_id(Order()), "202612021905BP0123456789")

    def test_same_order_always_gives_the_same_id(self):
        self.assertEqual(self.p.request_id(Order()), self.p.request_id(Order()))

    def test_two_orders_never_share_an_id(self):
        self.assertNotEqual(self.p.request_id(Order()), self.p.request_id(Order(reference="BP9999999999")))


class CatalogTests(ProviderTestCase):
    def setUp(self):
        super().setUp()
        self.answers["service-variations"] = {"content": {"variations": [
            {"variation_code": "mtn-2gb", "name": "2GB", "variation_amount": "1000.00"},
            {"variation_code": "mtn-1gb", "name": "1GB", "variation_amount": "500.00"},
            {"variation_code": "free", "name": "Free", "variation_amount": "0"},
            {"variation_code": "", "name": "No code", "variation_amount": "100"}]}}

    def test_data_lists_all_four_networks_with_plans_cheapest_first(self):
        cat = self.p.catalog("data")
        self.assertEqual([x["code"] for x in cat["providers"]], ["mtn", "airtel", "glo", "9mobile"])
        self.assertEqual([x["code"] for x in cat["products"]["mtn"]], ["mtn-1gb", "mtn-2gb"])

    def test_zero_price_and_codeless_plans_are_dropped(self):
        codes = [x["code"] for x in self.p.catalog("data")["products"]["glo"]]
        self.assertNotIn("free", codes)
        self.assertNotIn("", codes)

    def test_airtime_and_electricity_have_no_products(self):
        self.assertEqual(self.p.catalog("airtime")["products"], {})
        self.assertEqual(self.p.catalog("electricity")["products"], {})

    def test_every_disco_is_offered_as_prepaid_and_postpaid(self):
        codes = [x["code"] for x in self.p.catalog("electricity")["providers"]]
        self.assertIn("ikeja-electric:prepaid", codes)
        self.assertIn("ikeja-electric:postpaid", codes)
        self.assertTrue(all(len(c) <= 30 for c in codes))             # BillPayment.provider_code is 30 characters

    def test_plan_list_is_cached(self):
        self.p.catalog("tv")
        calls = len(self.sent)
        self.p.catalog("tv")
        self.assertEqual(len(self.sent), calls)

    def test_a_failed_plan_fetch_gives_no_plans_and_is_not_cached(self):
        def boom(*a, **k):
            raise OSError("down")
        self.p._call = boom
        self.assertEqual(self.p.catalog("tv")["products"]["dstv"], [])
        self.p._call = lambda *a, **k: self.answers["service-variations"]
        self.assertTrue(self.p.catalog("tv")["products"]["dstv"])     # recovers on the next view

    def test_misspelled_varations_key_is_read(self):
        self.answers["service-variations"] = {"content": {"varations": [
            {"variation_code": "x", "name": "X", "variation_amount": "300"}]}}
        self.assertEqual(self.p.catalog("tv")["products"]["gotv"][0]["code"], "x")

    @override_settings(VTPASS_DISABLED="spectranet, smile-direct")
    def test_disabled_services_are_hidden(self):
        self.assertEqual(self.p.catalog("internet")["providers"], [])
        self.assertIsNone(self.p.price_of("internet", "spectranet", "mtn-1gb"))


class PriceTests(CatalogTests):
    def test_price_is_the_vtpass_price(self):
        self.assertEqual(self.p.price_of("data", "mtn", "mtn-1gb"), Decimal("500.00"))

    def test_unknown_plan_zero_price_and_unknown_provider_have_no_price(self):
        self.assertIsNone(self.p.price_of("data", "mtn", "nope"))
        self.assertIsNone(self.p.price_of("data", "mtn", "free"))
        self.assertIsNone(self.p.price_of("data", "nope", "mtn-1gb"))


class VerifyTests(ProviderTestCase):
    def test_electricity_sends_the_meter_type_and_returns_a_title_cased_name(self):
        self.answers["merchant-verify"] = {"code": "000", "content": {"Customer_Name": "JOHN DOE"}}
        self.assertEqual(self.p.verify_customer("electricity", "eko-electric:postpaid", "", "1010101010101"), "John Doe")
        self.assertEqual(self.last_body(), {"billersCode": "1010101010101", "serviceID": "eko-electric", "type": "postpaid"})

    def test_a_vtpass_error_means_not_confirmed(self):
        self.answers["merchant-verify"] = {"code": "000", "content": {"error": "Unable to verify"}}
        self.assertIsNone(self.p.verify_customer("tv", "dstv", "", "123"))

    def test_an_answer_without_a_name_means_not_confirmed(self):
        self.answers["merchant-verify"] = {"code": "000", "content": {}}
        self.assertIsNone(self.p.verify_customer("tv", "dstv", "", "123"))

    def test_jamb_is_verified_with_the_exam_type(self):
        self.answers["merchant-verify"] = {"content": {"Customer_Name": "A B"}}
        self.p.verify_customer("education", "jamb", "utme-mock", "0123456789")
        self.assertEqual(self.last_body()["type"], "utme-mock")

    def test_services_without_a_lookup_show_the_provider_name_and_call_nothing(self):
        self.assertEqual(self.p.verify_customer("data", "mtn", "x", "08011111111"), "MTN")
        self.assertEqual(self.sent, [])

    def test_a_network_error_raises_so_the_view_shows_its_own_message(self):
        def boom(*a, **k):
            raise OSError("down")
        self.p._call = boom
        with self.assertRaises(OSError):
            self.p.verify_customer("tv", "dstv", "", "123")


class PayloadTests(ProviderTestCase):
    def payload(self, **kw):
        return self.p._payload(Order(**kw))

    def test_airtime(self):
        body = self.payload(category="airtime", provider_code="9mobile", customer_ref="+2348031234567",
                            amount=Decimal("100.00"))
        self.assertEqual((body["serviceID"], body["phone"], body["amount"]), ("etisalat", "08031234567", 100))

    def test_data_uses_the_network_data_service_and_the_plan_code(self):
        body = self.payload()
        self.assertEqual((body["serviceID"], body["variation_code"], body["billersCode"]),
                         ("mtn-data", "mtn-1gb", "08099999999"))

    def test_dstv_and_gotv_buy_the_chosen_bouquet_startimes_does_not_send_a_subscription_type(self):
        self.assertEqual(self.payload(category="tv", provider_code="dstv", customer_ref="1212121212")["subscription_type"], "change")
        self.assertNotIn("subscription_type",
                         self.payload(category="tv", provider_code="startimes", customer_ref="1212121212"))

    def test_electricity_sends_the_meter_type_as_the_variation(self):
        body = self.payload(category="electricity", provider_code="ikeja-electric:postpaid",
                            customer_ref="1010101010101", amount=Decimal("2500.00"))
        self.assertEqual((body["serviceID"], body["variation_code"], body["amount"]),
                         ("ikeja-electric", "postpaid", 2500))

    def test_the_customer_phone_comes_from_the_account_in_local_format(self):
        self.assertEqual(self.payload(category="tv", provider_code="gotv", customer_ref="1212121212")["phone"], "08012345678")

    def test_waec_registration_uses_a_phone_number_when_given_otherwise_the_account_phone(self):
        a = self.payload(category="education", provider_code="waec-registration", customer_ref="08077777777")
        b = self.payload(category="education", provider_code="waec-registration", customer_ref="ABCDE12345")
        self.assertEqual((a["billersCode"], b["billersCode"]), ("08077777777", "08012345678"))

    def test_fractional_amounts_stay_fractional(self):
        self.assertEqual(self.payload(amount=Decimal("99.50"))["amount"], 99.5)

    def test_unknown_provider_raises(self):
        with self.assertRaises(VTpassError):
            self.payload(provider_code="nope")

    def test_betting_is_not_supported(self):
        with self.assertRaises(VTpassError):
            self.payload(category="betting", provider_code="x")


class ResultTests(ProviderTestCase):
    def buy(self, answer):
        self.answers["pay"] = answer
        return self.p.purchase(Order())

    def test_delivered_is_success_with_the_vtpass_reference(self):
        r = self.buy(delivered())
        self.assertEqual((r.status, r.provider_reference), ("success", "TX1"))

    def test_electricity_token_is_returned(self):
        r = self.buy(delivered(token="1234-5678-9012", purchased_code="Token : 1234-5678-9012"))
        self.assertEqual(r.token, "1234-5678-9012")

    def test_exam_pins_are_returned_as_serial_and_pin(self):
        r = self.buy(delivered(cards=[{"Serial": "S1", "Pin": "P1"}, {"Serial": "S2", "Pin": "P2"}]))
        self.assertEqual(r.token, "Serial S1 Pin P1; Serial S2 Pin P2")

    def test_token_is_cut_to_fit_the_column(self):
        self.assertLessEqual(len(self.buy(delivered(token="9" * 400)).token), 255)

    def test_initiated_pending_and_processing_stay_pending(self):
        for status in ("initiated", "pending", "processing", ""):
            answer = {"code": "000", "content": {"transactions": {"status": status}}}
            self.assertEqual(self.buy(answer).status, "pending", status)

    def test_failed_and_reversed_are_failed(self):
        for status in ("failed", "reversed"):
            answer = {"code": "000", "content": {"transactions": {"status": status}}}
            self.assertEqual(self.buy(answer).status, "failed", status)

    def test_processing_and_duplicate_codes_are_pending_not_failed(self):
        for code in ("099", "019"):
            self.assertEqual(self.buy({"code": code}).status, "pending", code)

    def test_an_unrecognised_code_is_pending_never_a_refund(self):
        self.assertEqual(self.buy({"code": "777"}).status, "pending")
        self.assertEqual(self.buy({}).status, "pending")

    def test_clear_failure_codes_fail_with_a_safe_message(self):
        for code in ("016", "012", "010", "018", "028", "087"):
            r = self.buy({"code": code, "response_description": "wallet low, key sk_live_secret"})
            self.assertEqual(r.status, "failed", code)
            self.assertNotIn("sk_live", r.message)
            self.assertNotIn("wallet", r.message.lower())

    def test_amount_errors_say_so(self):
        self.assertIn("amount", self.buy({"code": "014"}).message.lower())

    def test_account_side_problems_are_logged_for_you(self):
        with self.assertLogs("biller.providers.vtpass", level="ERROR"):
            self.buy({"code": "028"})

    def test_purchase_sends_to_pay_with_the_stable_request_id(self):
        self.buy(delivered())
        method, path, body = self.sent[-1]
        self.assertEqual((method, path, body["request_id"]), ("POST", "pay", "202612021905BP0123456789"))

    def test_a_network_error_raises_so_the_order_stays_processing(self):
        def boom(*a, **k):
            raise OSError("timed out")
        self.p._call = boom
        with self.assertRaises(OSError):
            self.p.purchase(Order())


class RequeryTests(ProviderTestCase):
    def test_requery_uses_the_same_request_id(self):
        self.answers["requery"] = delivered()
        r = self.p.requery(Order())
        self.assertEqual((r.status, self.last_body()), ("success", {"request_id": "202612021905BP0123456789"}))

    def test_a_missing_record_is_not_trusted_straight_away(self):
        self.answers["requery"] = {"code": "000", "response_description": "TRANSACTION NOT FOUND"}
        self.assertEqual(self.p.requery(Order(submitted_at=dj_timezone.now())).status, "pending")

    def test_a_missing_record_after_ten_minutes_means_it_never_happened(self):
        self.answers["requery"] = {"code": "000", "response_description": "TRANSACTION NOT FOUND"}
        old = dj_timezone.now() - timedelta(minutes=30)
        self.assertEqual(self.p.requery(Order(submitted_at=old)).status, "failed")

    def test_a_still_pending_purchase_is_never_failed_by_age(self):
        self.answers["requery"] = {"code": "000", "content": {"transactions": {"status": "pending"}}}
        old = dj_timezone.now() - timedelta(hours=5)
        self.assertEqual(self.p.requery(Order(submitted_at=old)).status, "pending")

    def test_an_order_never_sent_is_not_failed(self):
        self.answers["requery"] = {"code": "000", "response_description": "TRANSACTION NOT FOUND"}
        self.assertEqual(self.p.requery(Order(submitted_at=None)).status, "pending")


class _Handler(BaseHTTPRequestHandler):
    seen = []
    mode = "ok"

    def log_message(self, *args):
        pass

    def _send(self, code, text):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(text.encode())

    def _record(self, body=None):
        type(self).seen.append((self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body))

    def do_GET(self):
        self._record()
        self._send(200, json.dumps({"content": {"variations": [
            {"variation_code": "gotv-max", "name": "GOtv Max", "variation_amount": "7200"}]}}))

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self._record(body)
        if type(self).mode == "html":
            return self._send(502, "<html>bad gateway</html>")
        self._send(200, json.dumps(delivered(token="9876-5432")))


@override_settings(**KEYS)
class HttpTests(SimpleTestCase):
    """The real request code, against a local fake server."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        super().tearDownClass()

    def setUp(self):
        _Handler.seen, _Handler.mode = [], "ok"
        patcher = mock.patch.object(vtpass, "cache", FakeCache())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.p = VTpassProvider()
        self.p.base = f"http://127.0.0.1:{self.server.server_port}/api"

    def test_reads_send_the_public_key_and_never_the_secret_key(self):
        self.p.price_of("tv", "gotv", "gotv-max")
        method, path, headers, _ = _Handler.seen[-1]
        self.assertEqual(method, "GET")
        self.assertIn("serviceID=gotv", path)
        self.assertEqual((headers["api-key"], headers["public-key"]), ("AK", "PK"))
        self.assertNotIn("secret-key", headers)

    def test_buying_sends_the_secret_key_as_json_and_never_the_public_key(self):
        result = self.p.purchase(Order(category="tv", provider_code="gotv", product_code="gotv-max",
                                       customer_ref="1212121212", amount=Decimal("7200.00")))
        self.assertEqual((result.status, result.token), ("success", "9876-5432"))
        method, path, headers, body = _Handler.seen[-1]
        self.assertEqual((method, path, headers["secret-key"]), ("POST", "/api/pay", "SK"))
        self.assertNotIn("public-key", headers)
        self.assertEqual(body["amount"], 7200)

    def test_a_non_json_gateway_error_raises_so_nobody_is_refunded_on_a_guess(self):
        _Handler.mode = "html"
        with self.assertRaises(VTpassError):
            self.p.purchase(Order())

    def test_an_unreachable_server_raises(self):
        self.p.base = "http://127.0.0.1:1/api"
        with self.assertRaises(OSError):
            self.p.purchase(Order())
