from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.bonus import grant_welcome_bonus
from accounts.models import Account, AddressProof, WelcomeBonus
from accounts.tiers import earned, has_primary_id, has_required_ids, refresh_tier
from transactions.models import Transaction

from .helpers import make_account, make_user, make_verified

User = get_user_model()


def approved_address(user):
    return AddressProof.objects.create(
        user=user, line1="12 Admiralty Way", city="Lagos", state="Lagos", bill_date=date.today(),
        document="address/x.jpg", status="approved")


class IdRuleTests(TestCase):
    def test_the_tier_two_id_is_a_nin_passport_or_licence(self):
        self.assertFalse(has_primary_id(set()))
        self.assertFalse(has_primary_id({"bvn"}))
        for kind in ("nin", "passport", "drivers_license"):
            self.assertTrue(has_primary_id({kind}))

    def test_tier_three_needs_the_bvn_as_well(self):
        self.assertFalse(has_required_ids(set()))
        self.assertFalse(has_required_ids({"bvn"}))
        self.assertFalse(has_required_ids({"nin", "passport"}))
        for kind in ("nin", "passport", "drivers_license"):
            self.assertTrue(has_required_ids({"bvn", kind}))


@override_settings(KYC_ADDRESS_REQUIRED=True, KYC_EMAIL_REQUIRED=True, KYC_FACE_REQUIRED=True,
                   WELCOME_BONUS_ENABLED=False)
class TierTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.acc = make_account(self.user)

    def tier(self):
        self.user.refresh_from_db()
        return earned(self.user, Account.objects.get(pk=self.acc.pk))

    def face(self):
        Account.objects.filter(pk=self.acc.pk).update(face_verified_at=timezone.now())

    def email(self):
        User.objects.filter(pk=self.user.pk).update(email_verified_at=timezone.now())

    def test_nothing_verified_earns_nothing(self):
        self.assertEqual(self.tier(), 0)

    def test_an_id_alone_earns_nothing(self):
        make_verified(self.user, "nin")
        self.assertEqual(self.tier(), 0)

    def test_a_bvn_alone_earns_nothing(self):
        make_verified(self.user, "bvn")
        self.assertEqual(self.tier(), 0)

    def test_tier_two_needs_the_face_check_one_id_and_the_email(self):
        make_verified(self.user, "nin")
        self.assertEqual(self.tier(), 0)
        self.face()
        self.assertEqual(self.tier(), 0)          # still no email
        self.email()
        self.assertEqual(self.tier(), 1)

    def test_tier_three_needs_the_bvn_and_the_address_on_top(self):
        make_verified(self.user, "nin")
        self.face()
        self.email()
        make_verified(self.user, "bvn")
        self.assertEqual(self.tier(), 1)          # no address yet
        approved_address(self.user)
        self.assertEqual(self.tier(), 2)

    def test_any_government_id_works(self):
        for kind in ("nin", "passport", "drivers_license"):
            with self.subTest(kind=kind):
                user = make_user()
                acc = make_account(user, face_verified_at=timezone.now())
                User.objects.filter(pk=user.pk).update(email_verified_at=timezone.now())
                make_verified(user, kind)
                user.refresh_from_db()
                self.assertEqual(earned(user, Account.objects.get(pk=acc.pk)), 1)

    def test_a_pending_or_rejected_address_does_not_count(self):
        make_verified(self.user, "nin")
        make_verified(self.user, "bvn")
        self.face()
        self.email()
        for status in ("pending", "rejected"):
            AddressProof.objects.filter(user=self.user).delete()
            AddressProof.objects.create(user=self.user, line1="12 Admiralty Way", city="Lagos",
                                        state="Lagos", bill_date=date.today(), document="a.jpg", status=status)
            self.assertEqual(self.tier(), 1)

    @override_settings(KYC_ADDRESS_REQUIRED=False)
    def test_the_address_rule_can_be_switched_off(self):
        make_verified(self.user, "nin")
        make_verified(self.user, "bvn")
        self.face()
        self.email()
        self.assertEqual(self.tier(), 2)

    def test_refresh_raises_the_tier(self):
        make_verified(self.user, "nin")
        self.face()
        self.email()
        self.user.refresh_from_db()
        refresh_tier(self.user)
        self.acc.refresh_from_db()
        self.assertEqual(self.acc.kyc_tier, 1)

    def test_refresh_never_lowers_a_tier(self):
        Account.objects.filter(pk=self.acc.pk).update(kyc_tier=2)
        refresh_tier(self.user)
        self.acc.refresh_from_db()
        self.assertEqual(self.acc.kyc_tier, 2)

    def test_refresh_ignores_a_closed_account(self):
        make_verified(self.user, "nin")
        Account.objects.filter(pk=self.acc.pk).update(closed_at=timezone.now())
        self.assertIsNone(refresh_tier(self.user))


@override_settings(WELCOME_BONUS_ENABLED=True, WELCOME_BONUS_AMOUNT="1000", WELCOME_BONUS_BUDGET="5000",
                   WELCOME_BONUS_NEEDS_FACE=False, KYC_EMAIL_REQUIRED=True, KYC_FACE_REQUIRED=True)
class BonusTests(TestCase):
    """The gift is paid when the account reaches Tier 2 (kyc_tier 1)."""

    def setUp(self):
        self.user = make_user()
        self.acc = make_account(self.user)
        patcher = mock.patch("accounts.bonus.send_credit_offer")
        patcher.start()
        self.addCleanup(patcher.stop)

    def balance(self, acc=None):
        return Account.objects.get(pk=(acc or self.acc).pk).balance

    def tier_two(self, acc=None):
        Account.objects.filter(pk=(acc or self.acc).pk).update(kyc_tier=1)

    def test_tier_two_pays(self):
        self.tier_two()
        self.assertIsNotNone(grant_welcome_bonus(self.user))
        self.assertEqual(self.balance(), Decimal("1000"))

    def test_reaching_tier_two_through_the_steps_pays(self):
        make_verified(self.user, "nin")
        Account.objects.filter(pk=self.acc.pk).update(face_verified_at=timezone.now())
        User.objects.filter(pk=self.user.pk).update(email_verified_at=timezone.now())
        self.user.refresh_from_db()
        refresh_tier(self.user)
        self.assertEqual(self.balance(), Decimal("1000"))
        self.assertEqual(WelcomeBonus.objects.filter(user=self.user).count(), 1)

    def test_it_is_recorded_as_a_transaction(self):
        self.tier_two()
        bonus = grant_welcome_bonus(self.user)
        tx = Transaction.objects.get(account=self.acc, reference=bonus.reference)
        self.assertEqual((tx.transaction_type, tx.amount, tx.description), ("deposit", Decimal("1000"), "Welcome bonus"))

    def test_below_tier_two_does_not_pay(self):
        make_verified(self.user, "nin")
        make_verified(self.user, "bvn")
        self.assertIsNone(grant_welcome_bonus(self.user))
        self.assertEqual(self.balance(), Decimal("0"))

    def test_it_pays_only_once(self):
        self.tier_two()
        grant_welcome_bonus(self.user)
        self.assertIsNone(grant_welcome_bonus(self.user))
        self.assertEqual(self.balance(), Decimal("1000"))
        self.assertEqual(WelcomeBonus.objects.filter(user=self.user).count(), 1)

    @override_settings(WELCOME_BONUS_BUDGET="1500")
    def test_it_stops_when_the_budget_is_used_up(self):
        self.tier_two()
        self.assertIsNotNone(grant_welcome_bonus(self.user))
        second = make_user()
        acc = make_account(second)
        self.tier_two(acc)
        self.assertIsNone(grant_welcome_bonus(second))
        self.assertEqual(self.balance(acc), Decimal("0"))

    @override_settings(WELCOME_BONUS_ENABLED=False)
    def test_it_can_be_switched_off(self):
        self.tier_two()
        self.assertIsNone(grant_welcome_bonus(self.user))

    def test_a_closed_account_is_not_paid(self):
        self.tier_two()
        Account.objects.filter(pk=self.acc.pk).update(closed_at=timezone.now())
        self.assertIsNone(grant_welcome_bonus(self.user))

    @override_settings(WELCOME_BONUS_NEEDS_FACE=True)
    def test_it_needs_the_face_check_when_that_rule_is_on(self):
        self.tier_two()
        self.assertIsNone(grant_welcome_bonus(self.user))            # no face check yet
        Account.objects.filter(pk=self.acc.pk).update(face_verified_at=timezone.now())
        with mock.patch("face_auth.service.face_is_unique", return_value=True):
            self.assertIsNotNone(grant_welcome_bonus(self.user))
