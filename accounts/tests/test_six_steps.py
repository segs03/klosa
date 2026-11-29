from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts import hub, tiers
from accounts.models import Account, AddressProof, KYCApplication, VerifiedDocument, WelcomeBonus
from accounts.services import create_customer_account
from face_auth.models import FaceSession

User = get_user_model()
RULES = dict(KYC_FACE_REQUIRED=True, KYC_EMAIL_REQUIRED=True, KYC_ADDRESS_REQUIRED=True,
             WELCOME_BONUS_ENABLED=True, WELCOME_BONUS_AMOUNT="1000", WELCOME_BONUS_BUDGET="1000000",
             WELCOME_BONUS_NEEDS_FACE=True)
_n = [0]


def make_user():
    _n[0] += 1
    u = User.objects.create_user(username=f"six{_n[0]}", password="pw-12345-xyz", phone_number=f"23480000{_n[0]:05d}")
    return u, create_customer_account(u)


def add_id(user, doc):
    digest = f"{doc}-{user.pk}"
    app = KYCApplication.objects.create(user=user, country_code="NG", document_type=doc, legal_name="Ada Obi",
                                        date_of_birth=date(1990, 1, 1), identity_digest=digest, status="verified")
    VerifiedDocument.objects.create(user=user, document_type=doc, identity_digest=digest,
                                    verified_at=timezone.now(), source_application=app)


def add_face(user):
    Account.objects.filter(user=user).update(face_verified_at=timezone.now())


def add_email(user):
    User.objects.filter(pk=user.pk).update(email=f"{user.username}@example.com", email_verified_at=timezone.now())
    user.refresh_from_db()


def add_address(user):
    AddressProof.objects.create(user=user, line1="1 Marina", city="Lagos", state="Lagos", bill_date=date.today(),
                                document="address/x.pdf", status="approved")


def tier_of(user):
    tiers.refresh_tier(user)
    return Account.objects.get(user=user).kyc_tier


@override_settings(**RULES)
@mock.patch("accounts.bonus._face_ok", return_value=True)
@mock.patch("accounts.bonus.send_credit_offer", return_value=None)
class SixStepTests(TestCase):
    def test_phone_only_stays_on_tier_1(self, *_):
        u, _acc = make_user()
        self.assertEqual(tier_of(u), 0)

    def test_tier_2_needs_the_face_check_one_id_and_the_email(self, *_):
        for have in [("id",), ("face",), ("email",), ("id", "face"), ("id", "email"), ("face", "email")]:
            u, _acc = make_user()
            if "id" in have:
                add_id(u, "nin")
            if "face" in have:
                add_face(u)
            if "email" in have:
                add_email(u)
            self.assertEqual(tier_of(u), 0, have)
        u, _acc = make_user()
        add_face(u)
        add_id(u, "passport")
        add_email(u)
        self.assertEqual(tier_of(u), 1)

    def test_bvn_alone_does_not_open_tier_2(self, *_):
        u, _acc = make_user()
        add_face(u)
        add_email(u)
        add_id(u, "bvn")
        self.assertEqual(tier_of(u), 0)

    def test_tier_3_needs_the_bvn_and_the_address(self, *_):
        u, _acc = make_user()
        add_face(u)
        add_id(u, "nin")
        add_email(u)
        self.assertEqual(tier_of(u), 1)
        add_id(u, "bvn")
        self.assertEqual(tier_of(u), 1)          # BVN without the address
        add_address(u)
        self.assertEqual(tier_of(u), 2)

    def test_tier_3_needs_the_address_as_well(self, *_):
        u, _acc = make_user()
        add_face(u)
        add_id(u, "nin")
        add_email(u)
        add_address(u)
        self.assertEqual(tier_of(u), 1)          # address without the BVN

    def test_the_gift_is_paid_when_tier_2_is_reached_and_only_once(self, *_):
        u, acc = make_user()
        add_face(u)
        add_id(u, "nin")
        tiers.refresh_tier(u)
        self.assertFalse(WelcomeBonus.objects.filter(user=u).exists())      # no email yet
        add_email(u)
        tiers.refresh_tier(u)
        self.assertEqual(WelcomeBonus.objects.filter(user=u).count(), 1)
        self.assertEqual(Account.objects.get(user=u).balance, Decimal("1000"))
        tiers.refresh_tier(u)
        add_id(u, "bvn")
        add_address(u)
        tiers.refresh_tier(u)
        self.assertEqual(WelcomeBonus.objects.filter(user=u).count(), 1)
        self.assertEqual(Account.objects.get(user=u).balance, Decimal("1000"))

    def test_the_gift_is_not_paid_below_tier_2(self, *_):
        from accounts.bonus import grant_welcome_bonus
        u, _acc = make_user()
        add_face(u)
        add_id(u, "nin")                         # no email, so still Tier 1
        self.assertIsNone(grant_welcome_bonus(u))

    def test_a_passed_face_session_counts_as_the_face_check(self, *_):
        u, acc = make_user()
        self.assertFalse(tiers.face_ok(u, acc))
        FaceSession.objects.create(user=u, purpose="signup", status="passed", nonce_hash="x",
                                   expires_at=timezone.now())
        self.assertTrue(tiers.face_ok(u, acc))

    def test_the_hub_shows_the_six_steps_in_order_and_locks_tier_3_until_tier_2(self, *_):
        u, acc = make_user()
        steps, nxt, done, _again = hub.build(u, acc)
        self.assertEqual([s["title"] for s in steps],
                         ["Phone number", "Face check", "Government ID", "Email address",
                          "Bank verification number (BVN)", "Proof of address"])
        self.assertTrue(steps[4]["locked"] and steps[5]["locked"])
        self.assertEqual(nxt["title"], "Face check")
        add_face(u)
        add_id(u, "nin")
        add_email(u)
        tiers.refresh_tier(u)
        acc.refresh_from_db()
        steps, nxt, done, _again = hub.build(u, acc)
        self.assertEqual(done, 4)
        self.assertFalse(steps[4]["locked"] or steps[5]["locked"])
        self.assertEqual(nxt["title"], "Bank verification number (BVN)")
