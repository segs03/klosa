from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.bonus import grant_welcome_bonus
from accounts.models import Account, KYCApplication, VerifiedDocument, WelcomeBonus
from accounts.services import close_customer_account

User = get_user_model()
GIFT = dict(WELCOME_BONUS_ENABLED=True, WELCOME_BONUS_AMOUNT="200000", WELCOME_BONUS_BUDGET="5000000",
            WELCOME_BONUS_NEEDS_FACE=False)


def customer(name, phone, digest):
    """A customer with a verified NIN. The same digest means the same person's ID."""
    u = User.objects.create_user(name, password="x", phone_number=phone, email=f"{name}@example.com")
    acc = Account.objects.create(user=u, account_number=f"10{u.pk:08d}")
    app = KYCApplication.objects.create(user=u, country_code="NG", document_type="nin", legal_name="Ada Obi",
                                        date_of_birth=date(1990, 1, 1), identity_digest=digest, status="verified")
    VerifiedDocument.objects.create(user=u, document_type="nin", identity_digest=digest,
                                    verified_at=timezone.now(), source_application=app)
    return u, acc


class ClosingFreesTheCustomerTests(TestCase):
    def test_closing_frees_the_phone_email_and_ids_but_keeps_the_kyc_history(self):
        u, acc = customer("old", "+2348011111111", "a" * 64)
        close_customer_account(u, acc)
        u.refresh_from_db()
        self.assertEqual((u.phone_number, u.email, u.email_normalized), (None, None, None))
        self.assertFalse(VerifiedDocument.objects.filter(user=u).exists())
        self.assertTrue(KYCApplication.objects.filter(user=u).exists())
        # the same person can register again with the same phone, email and ID
        again = User.objects.create_user("again", password="x", phone_number="+2348011111111", email="old@example.com")
        app = KYCApplication.objects.create(user=again, country_code="NG", document_type="nin", legal_name="Ada Obi",
                                            date_of_birth=date(1990, 1, 1), identity_digest="a" * 64, status="verified")
        VerifiedDocument.objects.create(user=again, document_type="nin", identity_digest="a" * 64,
                                        verified_at=timezone.now(), source_application=app)


class ReleaseCommandTests(TestCase):
    def test_an_old_closed_account_is_released_by_id_and_an_open_one_is_not(self):
        u, acc = customer("old", "+2348011111111", "c" * 64)
        with self.assertRaises(CommandError):
            call_command("release_closed", str(u.pk))
        Account.objects.filter(pk=acc.pk).update(closed_at=timezone.now())
        call_command("release_closed", str(u.pk))
        u.refresh_from_db()
        self.assertEqual((u.phone_number, u.email, u.email_normalized, u.is_active), (None, None, None, False))
        self.assertFalse(VerifiedDocument.objects.filter(user=u).exists())
        self.assertTrue(KYCApplication.objects.filter(user=u).exists())

    def test_staff_and_unknown_accounts_are_refused(self):
        boss = User.objects.create_user("boss", password="x", phone_number="+2348022222222", is_staff=True)
        Account.objects.create(user=boss, account_number="1000000002", closed_at=timezone.now())
        for who in (str(boss.pk), "999999"):
            with self.assertRaises(CommandError):
                call_command("release_closed", who)


@override_settings(**GIFT)
class OneGiftPerPersonTests(TestCase):
    def setUp(self):
        patcher = mock.patch("accounts.bonus.send_credit_offer")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tier_two(self, acc):
        Account.objects.filter(pk=acc.pk).update(kyc_tier=1)

    def test_the_same_id_cannot_collect_the_gift_twice(self):
        old, old_acc = customer("old", "+2348011111111", "b" * 64)
        WelcomeBonus.objects.create(user=old, amount=Decimal("200000"), reference="WB1")
        close_customer_account(old, old_acc)                       # frees the ID but keeps the application
        new, acc = customer("new", "+2348033333333", "b" * 64)
        self.tier_two(acc)
        self.assertIsNone(grant_welcome_bonus(new))
        self.assertEqual(Account.objects.get(pk=acc.pk).balance, Decimal("0"))

    def test_a_different_person_still_gets_the_gift(self):
        old, old_acc = customer("old", "+2348011111111", "b" * 64)
        WelcomeBonus.objects.create(user=old, amount=Decimal("200000"), reference="WB1")
        close_customer_account(old, old_acc)
        other, acc = customer("other", "+2348044444444", "d" * 64)
        self.tier_two(acc)
        self.assertIsNotNone(grant_welcome_bonus(other))
        self.assertEqual(Account.objects.get(pk=acc.pk).balance, Decimal("200000"))

    def test_an_application_without_an_id_number_blocks_nobody(self):
        old, old_acc = customer("old", "+2348011111111", "b" * 64)
        WelcomeBonus.objects.create(user=old, amount=Decimal("200000"), reference="WB1")
        KYCApplication.objects.filter(user=old).update(identity_digest="")        # an application with no digest
        other, acc = customer("other", "+2348044444444", "d" * 64)
        KYCApplication.objects.create(user=other, country_code="NG", document_type="bvn", legal_name="Ada Obi",
                                      date_of_birth=date(1990, 1, 1), identity_digest="", status="pending")
        self.tier_two(acc)
        self.assertIsNotNone(grant_welcome_bonus(other))
