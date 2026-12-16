from datetime import timedelta
from types import SimpleNamespace as NS
from unittest import mock

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import NoReverseMatch
from django.utils import timezone

from accounts.welcome import welcome_hint

REV = "accounts.welcome.reverse"


def user(days_old=1, staff=False):
    return NS(is_staff=staff, date_joined=timezone.now() - timedelta(days=days_old),
              first_name="Ada", pk=7, get_username=lambda: "ada")


def acct(pin=""):
    return NS(pin_hash=pin)


class WelcomeHintTests(SimpleTestCase):
    def hint(self, u=None, a="default", **kw):
        kw.setdefault("has_beneficiary", False); kw.setdefault("has_card", False)
        with mock.patch(REV, return_value="/accounts/onboarding/"):
            return welcome_hint(u or user(), acct() if a == "default" else a, **kw)

    def test_new_customer_with_nothing_done_sees_all_three(self):
        h = self.hint()
        self.assertEqual(h["remaining"], 3)
        self.assertEqual([s["done"] for s in h["steps"]], [False, False, False])
        self.assertEqual(h["cta_url"], "/accounts/onboarding/")

    def test_done_steps_are_ticked_and_counted(self):
        h = self.hint(a=acct(pin="hash"), has_card=True)
        self.assertEqual([s["done"] for s in h["steps"]], [True, False, True])
        self.assertEqual(h["remaining"], 1)

    def test_nothing_to_show_when_everything_is_done(self):
        self.assertIsNone(self.hint(a=acct(pin="hash"), has_beneficiary=True, has_card=True))

    def test_not_for_old_accounts_staff_or_users_without_an_account(self):
        self.assertIsNone(self.hint(u=user(days_old=15)))
        self.assertIsNotNone(self.hint(u=user(days_old=13)))
        self.assertIsNone(self.hint(u=user(staff=True)))
        self.assertIsNone(self.hint(a=None))

    def test_missing_onboarding_url_does_not_break_the_home_page(self):
        with mock.patch(REV, side_effect=NoReverseMatch()):
            h = welcome_hint(user(), acct(), has_beneficiary=False, has_card=False)
        self.assertEqual(h["cta_url"], "")


class TemplateTests(SimpleTestCase):
    def render(self, hint):
        return render_to_string("accounts/_welcome_hint.html", {"welcome_hint": hint, "user": user()})

    def test_renders_steps_and_get_started_link(self):
        with mock.patch(REV, return_value="/accounts/onboarding/"):
            h = welcome_hint(user(), acct(pin="x"), has_beneficiary=False, has_card=False)
        html = self.render(h)
        self.assertIn("Welcome, Ada", html)
        self.assertIn("2 steps away", html)
        self.assertIn('href="/accounts/onboarding/"', html)
        self.assertIn('class="done"', html)
        self.assertIn('welcomeHint:7', html)
        self.assertIn("tap your name or photo", html)

    def test_renders_nothing_when_no_hint(self):
        self.assertEqual(self.render(None).strip(), "")

    def test_singular_wording_and_no_link_without_a_url(self):
        h = {"steps": [{"label": "Get a card", "done": False}], "cta_url": "", "remaining": 1}
        html = self.render(h)
        self.assertIn("1 step away", html)
        self.assertNotIn("welcome-hint-go", html.split("<script>")[0])
