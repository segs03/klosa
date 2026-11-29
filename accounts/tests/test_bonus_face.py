from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.bonus import grant_welcome_bonus
from accounts.models import Account, KYCApplication, VerifiedDocument, WelcomeBonus
from face_auth import vault
from face_auth.models import FaceEnrollment

User = get_user_model()
_n = iter(range(1, 10**6))


def customer(face=True, enrolled=True, tier=1):
    n = next(_n)
    u = User.objects.create_user(f"u{n}", password="x")
    acc = Account.objects.create(user=u, account_number=str(1000000000 + n))
    for kind in ("nin", "passport"):
        app = KYCApplication.objects.create(user=u, country_code="NG", document_type=kind, legal_name="Ada Obi",
                                            date_of_birth=date(1990, 1, 1), identity_document="kyc/x.jpg",
                                            identity_digest=f"{kind}{u.pk}".ljust(64, "0"), status="verified")
        VerifiedDocument.objects.create(user=u, document_type=kind, identity_digest=app.identity_digest,
                                        verified_at=timezone.now(), source_application=app)
    if face:
        Account.objects.filter(pk=acc.pk).update(face_verified_at=timezone.now())
    if enrolled:
        FaceEnrollment.objects.create(user=u, template_enc=vault.seal(b"template"))
    Account.objects.filter(pk=acc.pk).update(kyc_tier=tier)       # the gift is paid on Tier 2 (kyc_tier 1)
    return u, acc


@override_settings(WELCOME_BONUS_ENABLED=True, WELCOME_BONUS_AMOUNT="200000", WELCOME_BONUS_BUDGET="5000000",
                   KYC_BVN_REQUIRED=False, WELCOME_BONUS_NEEDS_FACE=True)
class BonusFaceTests(TestCase):
    def pay(self, user, sim=0.1):
        with mock.patch("face_auth.service.engine.similarity", return_value=sim):
            return grant_welcome_bonus(user)

    def test_two_staff_approved_ids_and_a_unique_verified_face_pay_once(self):
        u, acc = customer()
        self.assertIsNotNone(self.pay(u))
        self.assertIsNone(self.pay(u))
        acc.refresh_from_db()
        self.assertEqual(acc.balance, Decimal("200000"))

    def test_no_verified_face_no_gift(self):
        u, _ = customer(face=False)
        self.assertIsNone(self.pay(u))
        self.assertFalse(WelcomeBonus.objects.exists())

    def test_no_stored_face_template_no_gift(self):
        u, _ = customer(enrolled=False)
        self.assertIsNone(self.pay(u))

    def test_the_same_face_cannot_collect_it_twice(self):
        first, _ = customer()
        second, acc2 = customer()
        self.assertIsNotNone(self.pay(first, sim=0.1))
        self.assertIsNone(self.pay(second, sim=0.9))            # matches another account's face
        acc2.refresh_from_db()
        self.assertEqual(acc2.balance, Decimal("0"))

    def test_below_tier_two_no_gift(self):
        u, _ = customer(tier=0)
        self.assertIsNone(self.pay(u))