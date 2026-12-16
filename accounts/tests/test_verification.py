from types import SimpleNamespace as NS
from unittest import mock

from django.test import RequestFactory, SimpleTestCase

from accounts import verification as v

REV = "accounts.verification.reverse"
ACCT = "accounts.verification._account_for"


def user(first="Ada", last="Obi", legal=None):
    u = NS(first_name=first, last_name=last)
    if legal is not None:
        u.verified_identity = NS(source_application=NS(legal_name=legal))
    return u


def reverse(name):
    return {"accounts:profile": "/profile/", "accounts:verify_hub": "/verify/"}[name]


@mock.patch("accounts.verification._missing_steps", return_value=[])
@mock.patch(REV, side_effect=reverse)
class IdentityProblemTests(SimpleTestCase):
    def test_named_and_verified_is_fine(self, *_):
        self.assertIsNone(v.identity_problem(user(), NS(kyc_tier=1)))
        self.assertIsNone(v.identity_problem(user(), NS(kyc_tier=2)))

    def test_missing_or_blank_name_goes_to_profile(self, *_):
        for u in (user(first=""), user(last=""), user(first="   "), user(first=None)):
            p = v.identity_problem(u, NS(kyc_tier=2))
            self.assertEqual((p.kind, p.url), ("name", "/profile/"))

    def test_verified_legal_name_counts_as_a_name(self, *_):
        self.assertIsNone(v.identity_problem(user(first="", last="", legal="Ada Obi"), NS(kyc_tier=1)))
        self.assertEqual(v.identity_problem(user(first="", last="", legal="  "), NS(kyc_tier=1)).kind, "name")

    def test_legal_name_can_be_switched_off(self, *_):
        with mock.patch.object(v, "ACCEPT_KYC_LEGAL_NAME", False):
            self.assertEqual(v.identity_problem(user(first="", last="", legal="Ada Obi"), NS(kyc_tier=1)).kind, "name")

    def test_id_is_checked_before_name(self, *_):
        self.assertEqual(v.identity_problem(user(first=""), NS(kyc_tier=0)).kind, "id")

    def test_unverified_or_missing_account_goes_to_verify_hub(self, *_):
        for a in (NS(kyc_tier=0), NS(kyc_tier=None), NS(), None):
            p = v.identity_problem(user(), a)
            self.assertEqual((p.kind, p.url), ("id", "/verify/"))


@mock.patch("accounts.verification._missing_steps", return_value=[])
@mock.patch(REV, side_effect=reverse)
class DecoratorTests(SimpleTestCase):
    def call(self, u, account):
        view = mock.Mock(return_value="OK")
        req = RequestFactory().get("/credit/")
        req.user = u
        with mock.patch(ACCT, return_value=account), mock.patch("accounts.verification.messages") as m:
            resp = v.verified_customer_required(view)(req)
        return resp, view, m

    def test_blocked_user_is_redirected_with_a_message_and_view_never_runs(self, *_):
        resp, view, m = self.call(user(), NS(kyc_tier=0))
        self.assertEqual((resp.status_code, resp["Location"]), (302, "/verify/"))
        view.assert_not_called()
        m.warning.assert_called_once()
        self.assertIn("Verify your ID", m.warning.call_args[0][1])

    def test_nameless_user_is_sent_to_profile(self, *_):
        resp, view, _m = self.call(user(first=""), NS(kyc_tier=2))
        self.assertEqual(resp["Location"], "/profile/")
        view.assert_not_called()

    def test_verified_user_reaches_the_view(self, *_):
        resp, view, m = self.call(user(), NS(kyc_tier=1))
        self.assertEqual(resp, "OK")
        view.assert_called_once()
        m.warning.assert_not_called()


@mock.patch(REV, side_effect=reverse)
class WordingTests(SimpleTestCase):
    def test_says_exactly_what_is_missing(self, _):
        with mock.patch("accounts.verification._missing_steps", return_value=["a face check", "your email"]):
            p = v.identity_problem(user(), NS(kyc_tier=0))
        self.assertEqual(p.message, "Finish your verification first: a face check, your email.")
        self.assertEqual(p.url, "/verify/")

    def test_falls_back_to_the_plain_message(self, _):
        with mock.patch("accounts.verification._missing_steps", return_value=[]):
            self.assertEqual(v.identity_problem(user(), NS(kyc_tier=0)).message, "Verify your ID first.")

    def test_a_failing_helper_never_breaks_the_gate(self, _):
        with mock.patch.dict("sys.modules", {"accounts.tiers": None}):
            self.assertEqual(v._missing_steps(user(), NS(kyc_tier=0)), [])
        self.assertEqual(v.identity_problem(user(), NS(kyc_tier=0)).kind, "id")
