from datetime import date

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from accounts.models import Account, AddressProof, KYCApplication, VerifiedDocument
from accounts.tiers import refresh_tier
from django.test import Client, TestCase, override_settings



User = get_user_model()


def doc(user, kind):
    app = KYCApplication.objects.create(
        user=user, country_code="NG", document_type=kind, legal_name="Ada Obi", date_of_birth=date(1990, 1, 1),
        identity_document="kyc/x.jpg", identity_digest=f"{kind}{user.pk}".ljust(64, "0"), status="verified")
    VerifiedDocument.objects.create(user=user, document_type=kind, identity_digest=app.identity_digest,
                                    verified_at=timezone.now(), source_application=app)


def approved_address(user):
    return AddressProof.objects.create(user=user, line1="12 Admiralty Way", city="Lagos", state="Lagos",
                                       bill_date=date.today(), document="address/x.jpg", status="approved")


@override_settings(KYC_ADDRESS_REQUIRED=True, KYC_EMAIL_REQUIRED=True, KYC_FACE_REQUIRED=True,
                   WELCOME_BONUS_ENABLED=False)
class TierTests(TestCase):
    """Tier 2 = face check + one ID (NIN, passport or licence) + verified email. Tier 3 adds the BVN and an address."""

    def setUp(self):
        self.u = User.objects.create_user("ann", password="pass12345")
        self.acc = Account.objects.create(user=self.u, account_number="1000000001")

    def tier(self):
        self.acc.refresh_from_db()
        return self.acc.tier

    def face(self):
        Account.objects.filter(pk=self.acc.pk).update(face_verified_at=timezone.now())

    def email(self):
        User.objects.filter(pk=self.u.pk).update(email="ann@example.com", email_verified_at=timezone.now())
        self.u.refresh_from_db()

    def tier_two_pieces(self, kind="nin"):
        self.face()
        doc(self.u, kind)
        self.email()

    def test_a_new_account_is_tier_one(self):
        self.assertEqual(self.acc.tier, 1)

    def test_the_face_check_one_id_and_the_email_make_tier_two(self):
        self.tier_two_pieces()
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 2)

    def test_each_missing_piece_holds_tier_two_back(self):
        for missing in ("face", "id", "email"):
            with self.subTest(missing=missing):
                Account.objects.filter(pk=self.acc.pk).update(kyc_tier=0, face_verified_at=None)
                VerifiedDocument.objects.all().delete()
                User.objects.filter(pk=self.u.pk).update(email_verified_at=None)
                self.u.refresh_from_db()
                if missing != "face":
                    self.face()
                if missing != "id":
                    doc(self.u, "nin")
                if missing != "email":
                    self.email()
                refresh_tier(self.u)
                self.assertEqual(self.tier(), 1)

    def test_any_government_id_works(self):
        for kind in ("nin", "passport", "drivers_license"):
            with self.subTest(kind=kind):
                Account.objects.filter(pk=self.acc.pk).update(kyc_tier=0)
                VerifiedDocument.objects.all().delete()
                self.tier_two_pieces(kind)
                refresh_tier(self.u)
                self.assertEqual(self.tier(), 2)

    def test_a_bvn_alone_is_not_the_tier_two_id(self):
        self.face()
        self.email()
        doc(self.u, "bvn")
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 1)

    def test_tier_three_needs_the_bvn_and_an_address_on_top(self):
        self.tier_two_pieces()
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 2)
        doc(self.u, "bvn")
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 2)          # no address yet
        approved_address(self.u)
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 3)

    def test_an_address_without_the_bvn_is_not_enough(self):
        self.tier_two_pieces()
        approved_address(self.u)
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 2)

    def test_the_bvn_and_address_cannot_skip_tier_two(self):
        doc(self.u, "bvn")
        approved_address(self.u)
        self.face()
        self.email()
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 1)          # no government ID

    def test_a_face_alone_changes_nothing(self):
        self.face()
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 1)

    def test_a_tier_is_never_lowered_and_a_closed_account_is_untouched(self):
        Account.objects.filter(pk=self.acc.pk).update(kyc_tier=2)
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 3)
        Account.objects.filter(pk=self.acc.pk).update(kyc_tier=0, closed_at=timezone.now())
        self.tier_two_pieces()
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 1)

    def test_the_upgrade_page_names_the_next_step(self):
        c = Client()
        c.login(username="ann", password="pass12345")
        url = reverse("accounts:upgrade")
        self.assertEqual(c.get(url).context["nxt"][1], reverse("face_auth:begin", args=["signup"]))
        self.face()
        self.assertEqual(c.get(url).context["nxt"][1], reverse("accounts:verify"))
        doc(self.u, "nin")
        self.assertEqual(c.get(url).context["nxt"][1], reverse("accounts:email"))
        self.email()
        self.assertIn("BVN", c.get(url).context["nxt"][0])
        doc(self.u, "bvn")
        self.assertEqual(c.get(url).context["nxt"][1], reverse("accounts:address"))
        approved_address(self.u)
        self.assertIsNone(c.get(url).context["nxt"])

    def test_recheck_needs_post_and_a_login(self):
        c = Client()
        self.assertEqual(c.post(reverse("accounts:recheck")).status_code, 302)
        c.login(username="ann", password="pass12345")
        self.assertEqual(c.get(reverse("accounts:recheck")).status_code, 405)
