from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Account
from face_auth.models import FaceSession

User = get_user_model()


class HubTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("ann", password="pass12345")
        self.acc = Account.objects.create(user=self.u, account_number="1000000001")
        self.c = Client()
        self.c.login(username="ann", password="pass12345")
        self.url = reverse("accounts:verify_hub")

    def steps(self):
        return {s["title"]: s for s in self.c.get(self.url).context["steps"]}

    def test_the_face_check_comes_first_and_the_rest_are_locked(self):
        s = self.steps()
        self.assertEqual(s["Face check"]["state"], "todo")
        self.assertTrue(s["Government ID"]["locked"])
        self.assertEqual(self.c.get(self.url).context["next"]["title"], "Face check")

    def test_the_six_steps_come_in_order_and_tier_three_waits_for_tier_two(self):
        steps = self.c.get(self.url).context["steps"]
        self.assertEqual([s["title"] for s in steps],
                         ["Phone number", "Face check", "Government ID", "Email address",
                          "Bank verification number (BVN)", "Proof of address"])
        s = {x["title"]: x for x in steps}
        self.assertTrue(s["Bank verification number (BVN)"]["locked"])
        self.assertTrue(s["Proof of address"]["locked"])
        Account.objects.filter(pk=self.acc.pk).update(face_verified_at=timezone.now(), kyc_tier=1)
        s = self.steps()
        self.assertFalse(s["Bank verification number (BVN)"]["locked"] or s["Proof of address"]["locked"])

    def test_a_passed_face_check_unlocks_the_id_step(self):
        FaceSession.objects.create(user=self.u, purpose="signup", status="passed", nonce_hash="x",
                                   expires_at=timezone.now(), decided_at=timezone.now())
        s = self.steps()
        self.assertEqual(s["Face check"]["state"], "done")
        self.assertFalse(s["Government ID"]["locked"])

    def test_a_face_check_in_review_shows_as_in_review(self):
        FaceSession.objects.create(user=self.u, purpose="upgrade", status="review", nonce_hash="x", expires_at=timezone.now())
        self.assertEqual(self.steps()["Face check"]["state"], "review")

    def test_the_page_needs_a_login(self):
        self.assertEqual(Client().get(self.url).status_code, 302)


class FaceStatusTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("ann", password="pass12345")
        Account.objects.create(user=self.u, account_number="1000000001")
        self.c = Client()
        self.c.login(username="ann", password="pass12345")

    def test_a_finished_check_goes_to_the_result_page_not_the_consent_screen(self):
        FaceSession.objects.create(user=self.u, purpose="upgrade", status="passed", nonce_hash="x",
                                   expires_at=timezone.now(), decided_at=timezone.now())
        r = self.c.get(reverse("face_auth:begin"))
        self.assertRedirects(r, reverse("face_auth:status"), fetch_redirect_response=False)
        self.assertEqual(self.c.get(reverse("face_auth:begin") + "?again=1").status_code, 200)

    def test_the_result_page_shows_each_state(self):
        for status, text in (("passed", "Face check passed"), ("review", "We are checking it"), ("failed", "Not accepted")):
            FaceSession.objects.all().delete()
            FaceSession.objects.create(user=self.u, purpose="upgrade", status=status, nonce_hash="x",
                                       expires_at=timezone.now(), reason="Try again")
            self.assertContains(self.c.get(reverse("face_auth:status")), text)