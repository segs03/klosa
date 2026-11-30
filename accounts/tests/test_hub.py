from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Account, AddressProof, KYCApplication, VerifiedDocument, WelcomeBonus
from face_auth.models import FaceEnrollment, FaceSession

from face_auth import vault



User = get_user_model()
RULES = dict(KYC_EMAIL_REQUIRED=True, KYC_ADDRESS_REQUIRED=True, KYC_FACE_REQUIRED=True,
             KYC_BVN_REQUIRED_FOR_TIER3=True)


@override_settings(**RULES)
class HubTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("ann", password="pass12345")
        self.acc = Account.objects.create(user=self.u, account_number="1000000001")
        self.c = Client()
        self.c.login(username="ann", password="pass12345")
        p = mock.patch("accounts.hub.bonus_amount", return_value=Decimal("200000"))
        p.start()
        self.addCleanup(p.stop)

    # ---- ways to make a step true
    def enrol(self):
        """An enrolled customer who has passed the face check (face_ok needs the pass, not just a template)."""
        FaceEnrollment.objects.create(user=self.u, template_enc=b"x")
        Account.objects.filter(pk=self.acc.pk).update(face_verified_at=timezone.now())

    def verified(self, kind):
        app = KYCApplication.objects.create(
            user=self.u, country_code="NG", document_type=kind, legal_name="Ada Obi", date_of_birth=date(1990, 1, 1),
            identity_document="kyc/x.jpg", identity_digest=f"{kind}{self.u.pk}".ljust(64, "0"), status="verified")
        VerifiedDocument.objects.create(user=self.u, document_type=kind, identity_digest=app.identity_digest,
                                        verified_at=timezone.now(), source_application=app)

    def application(self, status, kind="nin"):
        return KYCApplication.objects.create(
            user=self.u, country_code="NG", document_type=kind, legal_name="Ada Obi", date_of_birth=date(1990, 1, 1),
            identity_document="kyc/x.jpg", identity_digest=f"{kind}{status}".ljust(64, "0"), status=status)

    def email(self):
        User.objects.filter(pk=self.u.pk).update(email="ann@example.com", email_verified_at=timezone.now())

    def tier2(self):
        Account.objects.filter(pk=self.acc.pk).update(kyc_tier=1)

    def j(self):
        return self.c.get(reverse("accounts:verify_hub")).context["journey"]

    def state(self, key):
        return next(s for s in self.j().steps if s.key == key)

    # ---- tests
    def test_login_is_required(self):
        r = Client().get(reverse("accounts:verify_hub"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("login", r["Location"])

    def test_a_new_customer_starts_at_the_face_check(self):
        j = self.j()
        self.assertEqual((j.tier, j.done_count, j.current.key), (1, 1, "face"))
        self.assertEqual([s.locked for s in j.steps], [False, False, True, True, True, True])
        self.assertEqual(j.to_tier2, 3)

    def test_a_failed_face_check_says_why_and_lets_the_customer_retry(self):
        FaceSession.objects.create(user=self.u, purpose="signup", status="failed", prompts=[], nonce_hash="x",
                                   expires_at=timezone.now() + timedelta(minutes=5),
                                   reason="We could not see your face clearly.")
        s = self.state("face")
        self.assertEqual((s.state, s.note, s.current), ("rejected", "We could not see your face clearly.", True))

    def test_an_enrolled_face_moves_the_customer_to_the_id(self):
        self.enrol()
        j = self.j()
        self.assertEqual((self.state("face").state, j.current.key), ("done", "id"))

    def test_an_id_in_review_does_not_block_the_email_step(self):
        self.enrol()
        self.application("pending")
        j = self.j()
        self.assertEqual((self.state("id").state, j.current.key, j.waiting_review), ("review", "email", True))

    def test_more_info_and_a_rejection_send_the_customer_back_to_the_id(self):
        self.enrol()
        for status, state in (("additional_info", "more"), ("rejected", "rejected")):
            KYCApplication.objects.all().delete()
            self.application(status)
            self.assertEqual((self.state("id").state, self.j().current.key), (state, "id"), status)

    def test_bvn_and_address_wait_for_tier_two_so_the_gift_comes_first(self):
        self.enrol()
        self.application("pending")
        self.email()
        j = self.j()
        self.assertIsNone(j.current)                                 # nothing to do: the ID is with a person
        self.assertEqual(j.in_review.key, "id")
        self.assertTrue(self.state("bvn").locked and self.state("address").locked)

    def test_tier_two_opens_the_bvn(self):
        self.enrol()
        self.verified("passport")
        self.email()
        self.tier2()
        j = self.j()
        self.assertEqual((j.tier, j.current.key), (2, "bvn"))
        self.assertFalse(self.state("address").locked)               # BVN and address both open at Tier 2

    def test_everything_done_is_tier_three_with_nothing_left(self):
        self.enrol()
        self.verified("nin")
        self.verified("bvn")
        self.email()
        AddressProof.objects.create(user=self.u, line1="12 Admiralty Way", city="Lagos", state="Lagos",
                                    bill_date=date.today(), document="a/x.jpg", status="approved")
        Account.objects.filter(pk=self.acc.pk).update(kyc_tier=2)
        j = self.j()
        self.assertEqual((j.tier, j.done_count, j.current), (3, 6, None))

    def test_a_pending_address_shows_in_review(self):
        AddressProof.objects.create(user=self.u, line1="12 Admiralty Way", city="Lagos", state="Lagos",
                                    bill_date=date.today(), document="a/x.jpg", status="pending")
        self.assertEqual(self.state("address").state, "review")

    def test_a_rejected_address_can_be_sent_again(self):
        AddressProof.objects.create(user=self.u, line1="12 Admiralty Way", city="Lagos", state="Lagos",
                                    bill_date=date.today(), document="a/x.jpg", status="rejected")
        self.assertEqual(self.state("address").state, "rejected")

    @override_settings(KYC_EMAIL_REQUIRED=False)
    def test_the_email_step_counts_as_done_when_the_rule_is_off(self):
        self.assertEqual(self.state("email").state, "done")

    def test_the_gift_is_offered_before_tier_two_and_shown_after_it_is_paid(self):
        page = self.c.get(reverse("accounts:verify_hub"))
        self.assertContains(page, "200,000")
        self.assertContains(page, "welcome gift")
        WelcomeBonus.objects.create(user=self.u, amount=Decimal("200000"))
        page = self.c.get(reverse("accounts:verify_hub"))
        self.assertContains(page, "was added on")
        self.assertIsNone(page.context["bonus_amount"])

    def test_the_form_page_needs_the_face_check_first(self):
        r = self.c.get(reverse("accounts:verify"))
        self.assertContains(r, "face check first")
        
        



class FaceStartPageTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("ann", password="pass12345")
        Account.objects.create(user=self.u, account_number="1000000001")
        self.c = Client()
        self.c.login(username="ann", password="pass12345")

    def test_a_new_customer_gets_the_signup_check_and_text(self):
        r = self.c.get(reverse("face_auth:begin"))
        self.assertContains(r, "secure face template so we can recognise you")
        self.assertNotContains(r, "compares your photos with your ID")

    def test_a_customer_with_a_stored_face_gets_the_id_comparison_text(self):
        FaceEnrollment.objects.create(user=self.u, template_enc=vault.seal(b"t"))
        r = self.c.get(reverse("face_auth:begin"))
        self.assertContains(r, "compares your photos with your ID")

    def test_a_new_customer_with_no_id_can_start_the_face_check(self):
        r = self.c.post(reverse("face_auth:begin"), {"consent": "on"})
        self.assertRedirects(r, reverse("face_auth:capture"), fetch_redirect_response=False)
        self.assertEqual(FaceSession.objects.get().purpose, "signup")

    def test_the_check_needs_consent(self):
        self.c.post(reverse("face_auth:begin"), {})
        self.assertFalse(FaceSession.objects.exists())

    def test_the_page_needs_a_login(self):
        self.assertEqual(Client().get(reverse("face_auth:begin")).status_code, 302)
