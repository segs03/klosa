"""The Send button: "Send to Klosa" and "Send to other bank" both go through the one send form.

Run with:  python manage.py test transfers.tests.test_send_kind
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Account
from beneficiary.models import Beneficiary

User = get_user_model()


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="sender", password="pw-12345-xyz")
        Account.objects.update_or_create(user=self.user, defaults={"account_number": "9000000001", "kyc_tier": 1})
        # If your Beneficiary model needs more fields than these, add them here.
        self.klosa = Beneficiary.objects.create(
            owner=self.user, name="Ada Klosa", bank_name="Klosa Bank", bank_code=settings.KLOSA_BANK_CODE,
            account_number="9000000002", is_active=True)
        self.other = Beneficiary.objects.create(
            owner=self.user, name="Bayo Other", bank_name="Another Bank", bank_code="058",
            account_number="0123456789", is_active=True)
        self.client.force_login(self.user)
        self.url = reverse("transfers:send")

    def choices(self, response):
        return sorted(b.pk for b in response.context["form"].fields["beneficiary"].queryset)


class SendToKlosaTests(Base):
    def test_only_klosa_recipients_are_offered(self):
        response = self.client.get(self.url, {"type": "klosa"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.choices(response), [self.klosa.pk])

    def test_the_screen_is_labelled_and_remembers_its_kind(self):
        response = self.client.get(self.url, {"type": "klosa"})
        self.assertContains(response, "Send to Klosa")
        self.assertContains(response, 'name="type" value="klosa"')

    def test_an_other_bank_recipient_cannot_be_used_even_if_posted(self):
        token = self.client.get(self.url, {"type": "klosa"}).context["token"]
        response = self.client.post(self.url, {
            "type": "klosa", "token": token, "beneficiary": self.other.pk, "amount": "100", "pin": "1234"})
        self.assertEqual(response.status_code, 200)               # form is shown again with an error, nothing sent
        self.assertIn("beneficiary", response.context["form"].errors)

    def test_an_expired_page_comes_back_to_the_same_screen(self):
        self.client.get(self.url, {"type": "klosa"})
        response = self.client.post(self.url, {"type": "klosa", "token": "stale", "amount": "100", "pin": "1234"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].endswith("?type=klosa"))


class OtherBankTests(Base):
    def test_not_available_yet_so_it_goes_back_with_a_message(self):
        response = self.client.get(self.url, {"type": "bank"})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        followed = self.client.get(self.url)
        self.assertContains(followed, "not available yet")

    def test_posting_the_bank_type_cannot_send_anything(self):
        token = self.client.get(self.url).context["token"]
        response = self.client.post(self.url, {"type": "bank", "token": token, "amount": "100", "pin": "1234",
                                               "account_number": "9000000002"})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)


class OldBehaviourTests(Base):
    """The plain send screen, and a tap on a saved recipient, work exactly as before."""

    def test_the_plain_screen_lists_every_recipient(self):
        response = self.client.get(self.url)
        self.assertEqual(self.choices(response), sorted([self.klosa.pk, self.other.pk]))

    def test_an_unknown_type_is_ignored(self):
        response = self.client.get(self.url, {"type": "nonsense"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.choices(response), sorted([self.klosa.pk, self.other.pk]))

    def test_a_saved_recipient_link_still_preselects_them(self):
        response = self.client.get(self.url, {"to": self.klosa.pk})
        self.assertEqual(response.context["form"].initial["beneficiary"], self.klosa.pk)


class ChooserOnTheAccountPageTests(Base):
    def home(self):
        response = self.client.get(reverse("accounts:home"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_sheet_is_not_inside_a_hidden_tab_page(self):
        """Regression: it used to sit in the Recipients tab, so it only opened after that tab had been shown."""
        html = self.home()
        before = html[:html.index('id="sm"')]
        self.assertEqual(before.count("<section"), before.count("</section>"))

    def test_the_klosa_option_goes_into_the_send_form(self):
        self.assertIn(f"{self.url}?type=klosa", self.home())

    @override_settings(ALLOW_EXTERNAL_TRANSFERS=False)
    def test_the_bank_option_is_coming_soon_while_the_switch_is_off(self):
        html = self.home()
        # "Coming soon" also appears elsewhere on the page (the Light theme in Settings), so look for the chooser's own tag
        self.assertIn('<span class="sm-tag">Coming soon</span>', html)
        self.assertNotIn("?type=bank", html)

    @override_settings(ALLOW_EXTERNAL_TRANSFERS=True)
    def test_the_bank_option_links_into_the_send_form_when_the_switch_is_on(self):
        html = self.home()
        self.assertIn(f"{self.url}?type=bank", html)
        self.assertNotIn('<span class="sm-tag">Coming soon</span>', html)
        self.assertNotIn("sm-opt bank off", html)
