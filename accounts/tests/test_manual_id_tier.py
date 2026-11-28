from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts import tiers
from accounts.kyc_services import review_application
from accounts.models import Account, KYCApplication, VerifiedDocument
from accounts.tiers import refresh_tier
from face_auth import service as face
from face_auth.models import FaceSession

from .test_tiers import approved_address, doc

User = get_user_model()
OFF = dict(KYC_BVN_REQUIRED=False, KYC_EMAIL_REQUIRED=False, KYC_ADDRESS_REQUIRED=True, KYC_MANUAL_ID_NEEDS_FACE=True)


class Base(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("ann", password="pass12345")
        self.acc = Account.objects.create(user=self.u, account_number="1000000001")

    def tier(self):
        self.acc.refresh_from_db()
        return self.acc.tier

    def face_done(self):
        Account.objects.filter(pk=self.acc.pk).update(face_verified_at=timezone.now())

    def session(self, status="passed", decided_at=None, user=None):
        return FaceSession.objects.create(
            user=user or self.u, purpose="upgrade", status=status, prompts=["smile", "left", "open"],
            nonce_hash="x", expires_at=timezone.now() + timedelta(minutes=5), decided_at=decided_at or timezone.now())


@override_settings(**OFF)
class AnyOneIdTests(Base):
    def test_any_single_id_opens_tier_two(self):
        for kind in ("nin", "passport", "drivers_license", "bvn"):
            VerifiedDocument.objects.all().delete()
            Account.objects.filter(pk=self.acc.pk).update(kyc_tier=0)
            doc(self.u, kind)
            refresh_tier(self.u)
            self.assertEqual(self.tier(), 2, kind)

    def test_no_id_means_no_upgrade(self):
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 1)

    def test_tier_three_needs_two_different_ids_an_address_and_the_face(self):
        doc(self.u, "nin")
        doc(self.u, "passport")
        approved_address(self.u)
        self.face_done()
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 3)

    def test_each_missing_piece_holds_tier_three_back(self):
        for missing in ("second_id", "address", "face"):
            Account.objects.filter(pk=self.acc.pk).update(kyc_tier=0, face_verified_at=None)
            VerifiedDocument.objects.all().delete()
            from accounts.models import AddressProof
            AddressProof.objects.all().delete()
            doc(self.u, "nin")
            if missing != "second_id":
                doc(self.u, "passport")
            if missing != "address":
                approved_address(self.u)
            if missing != "face":
                self.face_done()
            refresh_tier(self.u)
            self.assertEqual(self.tier(), 2, missing)               # only Tier 2

    @override_settings(KYC_EMAIL_REQUIRED=True)
    def test_the_email_still_matters(self):
        doc(self.u, "nin")
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 1)


@override_settings(KYC_BVN_REQUIRED=True, KYC_EMAIL_REQUIRED=False, KYC_ADDRESS_REQUIRED=True)
class BvnModeTests(Base):
    def test_a_nin_alone_does_nothing_while_bvn_is_compulsory(self):
        doc(self.u, "nin")
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 1)

    def test_bvn_opens_tier_two(self):
        doc(self.u, "bvn")
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 2)

    def test_tier_three_needs_the_bvn_plus_one_more(self):
        doc(self.u, "nin")
        doc(self.u, "passport")
        approved_address(self.u)
        self.face_done()
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 1)                            # two manual IDs are not enough here
        doc(self.u, "bvn")
        refresh_tier(self.u)
        self.assertEqual(self.tier(), 3)


class RuleHelperTests(SimpleTestCase):
    @override_settings(KYC_BVN_REQUIRED=False)
    def test_open_rules(self):
        self.assertTrue(tiers.has_primary_id({"nin"}))
        self.assertFalse(tiers.has_primary_id(set()))
        self.assertTrue(tiers.has_required_ids({"nin", "passport"}))
        self.assertFalse(tiers.has_required_ids({"nin"}))
        self.assertFalse(tiers.has_required_ids({"junk", "other"}))   # unknown types never count

    @override_settings(KYC_BVN_REQUIRED=True)
    def test_bvn_rules(self):
        self.assertFalse(tiers.has_primary_id({"nin"}))
        self.assertTrue(tiers.has_primary_id({"bvn"}))
        self.assertFalse(tiers.has_required_ids({"nin", "passport"}))
        self.assertTrue(tiers.has_required_ids({"bvn", "nin"}))

    def test_the_tier_text_follows_the_setting(self):
        with override_settings(KYC_BVN_REQUIRED=True):
            self.assertIn("BVN", tiers.tier_text()[1][1])
        with override_settings(KYC_BVN_REQUIRED=False):
            self.assertNotIn("BVN verified", tiers.tier_text()[1][1])


@override_settings(**OFF)
class FaceBeforeApprovalTests(Base):
    def setUp(self):
        super().setUp()
        self.rev = User.objects.create_user("rev", password="pass12345", is_staff=True)
        self.rev.user_permissions.add(Permission.objects.get(codename="review_kycapplication"))
        p = mock.patch("accounts.bonus.grant_welcome_bonus")
        p.start()
        self.addCleanup(p.stop)

    def pending(self, kind="nin"):
        return KYCApplication.objects.create(
            user=self.u, country_code="NG", document_type=kind, legal_name="Ada Obi",
            date_of_birth=timezone.localdate().replace(year=1990), identity_document="kyc/x.jpg",
            identity_digest=f"{kind}{self.u.pk}".ljust(64, "0"), status="pending")

    def approve(self, app):
        return review_application(app.pk, self.rev, "approved", "ID matches the face check")

    def test_no_face_check_no_approval(self):
        app = self.pending()
        with self.assertRaises(ValidationError):
            self.approve(app)
        app.refresh_from_db()
        self.assertEqual(app.status, "pending")
        self.assertFalse(VerifiedDocument.objects.exists())

    def test_a_check_still_in_review_is_not_enough(self):
        app = self.pending()
        self.session(status="review")
        with self.assertRaises(ValidationError):
            self.approve(app)

    def test_a_failed_or_old_check_is_not_enough(self):
        app = self.pending()
        self.session(status="failed")
        self.session(status="passed", decided_at=app.submitted_at - timedelta(days=1))   # before this ID was sent
        with self.assertRaises(ValidationError):
            self.approve(app)

    def test_someone_elses_passed_check_does_not_count(self):
        app = self.pending()
        other = User.objects.create_user("bola", password="pass12345")
        self.session(status="passed", user=other)
        with self.assertRaises(ValidationError):
            self.approve(app)

    def test_a_passed_check_after_the_submission_allows_approval(self):
        for number, kind in enumerate(("nin", "passport", "drivers_license")):
            with self.subTest(kind=kind):
                self.u = User.objects.create_user(f"ann_{kind}", password="pass12345")
                self.acc = Account.objects.create(user=self.u, account_number=f"10000001{number:02d}")
                app = self.pending(kind)
                self.session(status="passed", decided_at=app.submitted_at + timedelta(minutes=5))
                self.assertEqual(self.approve(app).status, "verified", kind)
                self.assertTrue(VerifiedDocument.objects.filter(user=self.u, document_type=kind).exists())
                self.assertEqual(self.tier(), 2, kind)
                
                
    def test_a_rejection_never_needs_the_face_check(self):
        app = self.pending()
        self.assertEqual(review_application(app.pk, self.rev, "rejected", "Photo is unreadable").status, "rejected")

    @override_settings(KYC_MANUAL_ID_NEEDS_FACE=False)
    def test_the_rule_can_be_switched_off(self):
        self.assertEqual(self.approve(self.pending()).status, "verified")

    def test_the_helper_checks_the_time_window(self):
        now = timezone.now()
        self.session(status="passed", decided_at=now - timedelta(hours=1))
        self.assertTrue(face.face_matches_id(self.u, since=now - timedelta(hours=2)))
        self.assertFalse(face.face_matches_id(self.u, since=now))


@override_settings(**OFF)
class FaceStartGuardTests(Base):
    def test_cannot_start_without_an_id_or_a_pending_request(self):
        with self.assertRaises(ValidationError):
            face.start(self.u, "upgrade")

    def test_a_pending_manual_id_allows_it(self):
        KYCApplication.objects.create(
            user=self.u, country_code="NG", document_type="nin", legal_name="Ada Obi",
            date_of_birth=timezone.localdate().replace(year=1990), identity_document="kyc/x.jpg",
            identity_digest="a" * 64, status="pending")
        session, _ = face.start(self.u, "upgrade")
        self.assertEqual(session.status, "capturing")

    def test_a_request_without_a_document_does_not(self):
        KYCApplication.objects.create(
            user=self.u, country_code="NG", document_type="nin", legal_name="Ada Obi",
            date_of_birth=timezone.localdate().replace(year=1990), identity_document="",
            identity_digest="b" * 64, status="pending")
        with self.assertRaises(ValidationError):
            face.start(self.u, "upgrade")

    def test_a_closed_request_does_not(self):
        KYCApplication.objects.create(
            user=self.u, country_code="NG", document_type="nin", legal_name="Ada Obi",
            date_of_birth=timezone.localdate().replace(year=1990), identity_document="kyc/x.jpg",
            identity_digest="c" * 64, status="rejected")
        with self.assertRaises(ValidationError):
            face.start(self.u, "upgrade")

    def test_a_verified_id_allows_it(self):
        doc(self.u, "passport")
        session, _ = face.start(self.u, "upgrade")
        self.assertEqual((session.purpose, session.status), ("upgrade", "capturing"))


@override_settings(**OFF)
class UpgradePageTests(Base):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.login(username="ann", password="pass12345")

    def page(self):
        return self.c.get(reverse("accounts:upgrade")).context

    def pending(self):
        return KYCApplication.objects.create(
            user=self.u, country_code="NG", document_type="nin", legal_name="Ada Obi",
            date_of_birth=timezone.localdate().replace(year=1990), identity_document="kyc/x.jpg",
            identity_digest="d" * 64, status="pending")

    def test_a_new_customer_is_asked_for_any_id(self):
        nxt = self.page()["nxt"]
        self.assertEqual(nxt[1], reverse("accounts:verify"))
        self.assertIn("NIN", nxt[0])

    def test_a_pending_manual_id_sends_the_customer_to_the_face_check(self):
        self.pending()
        self.assertEqual(self.page()["nxt"][1], reverse("face_auth:begin", args=["upgrade"]))

    def test_after_the_face_check_it_says_the_id_is_being_reviewed(self):
        self.pending()
        self.session(status="review")
        self.assertIn("being reviewed", self.page()["nxt"][0])

    def test_one_id_done_asks_for_a_second_different_one(self):
        doc(self.u, "nin")
        ctx = self.page()
        self.assertIn("second", ctx["nxt"][0])
        checks = dict(ctx["checks"])
        self.assertTrue(checks["ID"])
        self.assertFalse(checks["Second ID"])

    @override_settings(KYC_BVN_REQUIRED=True)
    def test_in_bvn_mode_the_old_wording_returns(self):
        doc(self.u, "nin")
        ctx = self.page()
        self.assertIn("BVN", ctx["nxt"][0])
        self.assertIn("BVN", dict(ctx["checks"]))
