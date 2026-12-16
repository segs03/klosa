from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace as NS
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from accounts import credit_services as cs
from accounts.verification import Problem

GATE = Problem("id", "Verify your ID first.", "/verify/")


def account(days=90, balance="50000"):
    return NS(user=NS(), created_at=timezone.now() - timedelta(days=days), balance=Decimal(balance))


@override_settings(CREDIT_MIN_ACCOUNT_AGE_DAYS=30, CREDIT_MIN_BALANCE="10000")
class EligibilityGateTests(SimpleTestCase):
    def test_identity_problem_is_reported_before_any_other_rule(self):
        with mock.patch.object(cs, "identity_problem", return_value=GATE):
            self.assertEqual(cs.eligibility_problem(account(days=1, balance="0")), "Verify your ID first.")

    def test_verified_customer_falls_through_to_the_normal_rules(self):
        with mock.patch.object(cs, "identity_problem", return_value=None):
            self.assertIsNone(cs.eligibility_problem(account()))
            self.assertIn("days old", cs.eligibility_problem(account(days=1)))

    def test_check_eligibility_refuses_staff_approval_for_an_unverified_customer(self):
        with mock.patch.object(cs, "identity_problem", return_value=GATE):
            with self.assertRaisesMessage(ValidationError, "Verify your ID first."):
                cs.check_eligibility(account())


class SubmitGateTests(SimpleTestCase):
    """Calls the undecorated function, so no database or transaction is needed."""
    submit = staticmethod(cs.submit_credit_application.__wrapped__)

    def run_submit(self, gate):
        user = NS(is_authenticated=True)
        with mock.patch.object(cs, "identity_problem", return_value=gate), \
                mock.patch.object(cs, "Account") as A, mock.patch.object(cs, "CreditAccount") as C, \
                mock.patch.object(cs, "CreditApplication") as App, \
                mock.patch.object(cs, "_get_credit_policy",
                                  return_value=NS(minimum_limit=Decimal("1000"), maximum_limit=Decimal("1000000"))):
            A.objects.select_for_update.return_value.filter.return_value.first.return_value = NS(user=user)
            C.objects.filter.return_value.exists.return_value = False
            App.objects.filter.return_value.exists.return_value = False
            result = self.submit(user=user, requested_amount="50000")
            return result, App

    def test_unverified_customer_cannot_apply_and_nothing_is_saved(self):
        with mock.patch.object(cs, "identity_problem", return_value=GATE), \
                mock.patch.object(cs, "Account") as A, mock.patch.object(cs, "CreditApplication") as App:
            A.objects.select_for_update.return_value.filter.return_value.first.return_value = NS()
            with self.assertRaisesMessage(ValidationError, "Verify your ID first."):
                self.submit(user=NS(is_authenticated=True), requested_amount="50000")
        App.objects.create.assert_not_called()

    def test_verified_customer_can_apply(self):
        _, App = self.run_submit(None)
        App.objects.create.assert_called_once()
