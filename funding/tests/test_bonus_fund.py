"""Tests for the welcome bonus fund.

Run with:  python manage.py test funding.tests.test_bonus_fund

They cover: recording and verifying fund contributions (two-person rule, ledger entries, company capital limit),
paying the welcome bonus from the fund (and refusing it when the fund is empty), how bonuses are posted to the
ledger, and that the fund page is for Klosa staff only.
"""
import calendar
import itertools
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from accounts.bonus import grant_welcome_bonus
from accounts.models import Account, WelcomeBonus

from funding.accounting import add_journal_line, post_journal_entry
from funding.bonus_fund import (
    fund_balance,
    fund_ledger_check,
    fund_received,
    record_fund_contribution,
    reject_fund_contribution,
    verify_fund_contribution,
)
from funding.models import BonusFundContribution, FundingPeriod, Investor, JournalEntry
from funding.posting import post_pending
from funding.reports import account_balance

User = get_user_model()
D = Decimal

FUND_ON = dict(WELCOME_BONUS_ENABLED=True, WELCOME_BONUS_AMOUNT="200000", WELCOME_BONUS_NEEDS_FACE=False,
               WELCOME_BONUS_USE_FUND=True, WELCOME_BONUS_BUDGET="0")


def make_user(username, *codenames, staff=False):
    user = User.objects.create_user(username=username, password="pw-12345-xyz", email=f"{username}@example.com",
                                    is_staff=staff)
    perms = Permission.objects.filter(codename__in=codenames)
    assert perms.count() == len(set(codenames)), f"missing permissions: {codenames}"
    user.user_permissions.set(perms)
    return user


class FundBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_ledger", verbosity=0)
        today = timezone.localdate()
        cls.period = FundingPeriod.objects.create(
            start_date=today.replace(day=1),
            end_date=today.replace(day=calendar.monthrange(today.year, today.month)[1]), status="open")
        cls.recorder = make_user("recorder", "add_bonusfundcontribution", "view_bonusfundcontribution", staff=True)
        cls.verifier = make_user("verifier", "verify_bonusfundcontribution", "view_bonusfundcontribution", staff=True)
        cls.investor_user = make_user("investor")
        cls.investor = Investor.objects.create(user=cls.investor_user, legal_name="Test Investor")

    _seed = 0

    def put_company_capital(self, amount):
        """Give the company capital account (2100) a balance, the way a verified company contribution would."""
        FundBase._seed += 1
        journal = JournalEntry.objects.create(reference=f"SEED-COMPANY-{FundBase._seed}", period=self.period,
                                              description="seed", status="draft")
        add_journal_line(journal, "cash", amount, 0, "seed")
        add_journal_line(journal, "company_capital", 0, amount, "seed")
        post_journal_entry(journal)

    def record(self, amount="500000", source="investor", by=None, day=None):
        return record_fund_contribution(
            source_type=source, amount=amount, received_on=day or timezone.localdate(), note="",
            recorded_by=by or self.recorder, investor_id=self.investor.pk if source == "investor" else None)

    def fund(self, amount="500000"):
        """A verified investor contribution: puts `amount` into the fund."""
        c = self.record(amount)
        verify_fund_contribution(contribution_id=c.pk, verified_by=self.verifier)
        return c

    def journal_lines(self, contribution):
        journal = JournalEntry.objects.get(reference=f"JRN-{contribution.reference}")
        return journal, {(l.account.code, l.debit, l.credit) for l in journal.lines.select_related("account")}


# ======================================================================================== contributions

class RecordContributionTests(FundBase):
    def test_needs_the_record_permission(self):
        with self.assertRaises(PermissionDenied):
            self.record(by=self.verifier)          # the verifier may verify, not record

    def test_starts_pending_and_does_not_count_yet(self):
        c = self.record()
        self.assertEqual(c.status, "pending")
        self.assertEqual(fund_received(), D("0.00"))
        self.assertEqual(fund_balance(), D("0.00"))

    def test_rejects_bad_amounts(self):
        for bad in ("0", "-5", "abc", "nan"):
            with self.assertRaises(ValidationError, msg=bad):
                self.record(amount=bad)

    def test_rejects_a_future_date(self):
        with self.assertRaises(ValidationError):
            self.record(day=timezone.localdate() + timedelta(days=1))

    def test_investor_source_needs_an_active_investor(self):
        with self.assertRaises(ValidationError):
            record_fund_contribution(source_type="investor", amount="1000", received_on=timezone.localdate(),
                                     note="", recorded_by=self.recorder, investor_id=None)
        Investor.objects.filter(pk=self.investor.pk).update(is_active=False)
        with self.assertRaises(ValidationError):
            self.record()

    def test_unknown_source_is_refused(self):
        with self.assertRaises(ValidationError):
            self.record(source="somewhere")

    def test_an_investor_cannot_record_their_own_contribution(self):
        staff_investor = make_user("staffinv", "add_bonusfundcontribution", staff=True)
        own = Investor.objects.create(user=staff_investor, legal_name="Staff Investor")
        with self.assertRaises(PermissionDenied):
            record_fund_contribution(source_type="investor", amount="1000", received_on=timezone.localdate(),
                                     note="", recorded_by=staff_investor, investor_id=own.pk)


class VerifyContributionTests(FundBase):
    def test_the_person_who_recorded_it_cannot_verify_it(self):
        both = make_user("both", "add_bonusfundcontribution", "verify_bonusfundcontribution", staff=True)
        c = self.record(by=both)
        with self.assertRaises(PermissionDenied):
            verify_fund_contribution(contribution_id=c.pk, verified_by=both)

    def test_needs_the_verify_permission(self):
        c = self.record()
        with self.assertRaises(PermissionDenied):
            verify_fund_contribution(contribution_id=c.pk, verified_by=self.recorder)

    def test_an_investor_cannot_verify_their_own_money(self):
        staff_investor = make_user("staffinv2", "verify_bonusfundcontribution", staff=True)
        self.investor.user = staff_investor
        self.investor.save()
        c = self.record()
        with self.assertRaises(PermissionDenied):
            verify_fund_contribution(contribution_id=c.pk, verified_by=staff_investor)

    def test_investor_money_goes_cash_to_the_fund_account(self):
        c = self.record("500000")
        verify_fund_contribution(contribution_id=c.pk, verified_by=self.verifier)
        journal, lines = self.journal_lines(c)
        self.assertEqual(journal.status, "posted")
        self.assertEqual(lines, {("1000", D("500000.00"), D("0.00")), ("2400", D("0.00"), D("500000.00"))})
        self.assertEqual(account_balance("2400"), D("500000.00"))
        self.assertEqual(account_balance("2000"), D("0.00"))          # investor capital is untouched
        c.refresh_from_db()
        self.assertEqual((c.status, c.decided_by), ("verified", self.verifier))
        self.assertEqual(fund_received(), D("500000.00"))

    def test_company_money_moves_out_of_company_capital(self):
        self.put_company_capital("800000")
        c = self.record("300000", source="company")
        verify_fund_contribution(contribution_id=c.pk, verified_by=self.verifier)
        _, lines = self.journal_lines(c)
        self.assertEqual(lines, {("2100", D("300000.00"), D("0.00")), ("2400", D("0.00"), D("300000.00"))})
        self.assertEqual(account_balance("2100"), D("500000.00"))
        self.assertEqual(account_balance("2400"), D("300000.00"))

    def test_company_money_cannot_exceed_company_capital(self):
        self.put_company_capital("100000")
        c = self.record("300000", source="company")
        with self.assertRaises(ValidationError):
            verify_fund_contribution(contribution_id=c.pk, verified_by=self.verifier)
        c.refresh_from_db()
        self.assertEqual(c.status, "pending")
        self.assertEqual(account_balance("2400"), D("0.00"))

    def test_cannot_be_verified_twice(self):
        c = self.fund("500000")
        with self.assertRaises(ValidationError):
            verify_fund_contribution(contribution_id=c.pk, verified_by=self.verifier)
        self.assertEqual(account_balance("2400"), D("500000.00"))
        self.assertEqual(JournalEntry.objects.filter(reference=f"JRN-{c.reference}").count(), 1)

    def test_needs_an_open_period(self):
        c = self.record()
        FundingPeriod.objects.filter(pk=self.period.pk).update(status="review")
        with self.assertRaises(ValidationError):
            verify_fund_contribution(contribution_id=c.pk, verified_by=self.verifier)
        c.refresh_from_db()
        self.assertEqual(c.status, "pending")


class RejectContributionTests(FundBase):
    def test_rejecting_needs_a_reason_and_adds_nothing(self):
        c = self.record()
        with self.assertRaises(ValidationError):
            reject_fund_contribution(contribution_id=c.pk, rejected_by=self.verifier, reason="  ")
        reject_fund_contribution(contribution_id=c.pk, rejected_by=self.verifier, reason="Money never arrived")
        c.refresh_from_db()
        self.assertEqual(c.status, "rejected")
        self.assertEqual(fund_received(), D("0.00"))
        self.assertEqual(account_balance("2400"), D("0.00"))

    def test_a_rejected_contribution_cannot_be_verified_later(self):
        c = self.record()
        reject_fund_contribution(contribution_id=c.pk, rejected_by=self.verifier, reason="No funds")
        with self.assertRaises(ValidationError):
            verify_fund_contribution(contribution_id=c.pk, verified_by=self.verifier)


class RecordIntegrityTests(FundBase):
    def test_a_decided_record_cannot_be_changed_or_deleted(self):
        c = self.fund()
        c.refresh_from_db()
        c.amount = D("1.00")
        with self.assertRaises(ValidationError):
            c.save()
        with self.assertRaises(ValidationError):
            c.delete()


# ============================================================================================ paying bonuses

_customer_numbers = itertools.count(1)


class CustomerMixin:
    """New Klosa customers who have reached Tier 2, and a way to pay them the welcome bonus."""

    def new_customer(self):
        n = next(_customer_numbers)
        user = User.objects.create_user(username=f"cust{n}", password="pw-12345-xyz")
        Account.objects.update_or_create(user=user, defaults={"account_number": f"90000{n:05d}", "kyc_tier": 1})
        return user

    def grant(self, user):
        with patch("accounts.bonus.send_credit_offer"):
            return grant_welcome_bonus(user)


@override_settings(**FUND_ON)
class BonusFromFundTests(CustomerMixin, FundBase):

    def test_new_customer_is_paid_from_the_fund(self):
        self.fund("500000")
        user = self.new_customer()
        bonus = self.grant(user)
        self.assertIsNotNone(bonus)
        self.assertTrue(bonus.paid_from_fund)
        self.assertEqual(bonus.amount, D("200000.00"))
        self.assertEqual(Account.objects.get(user=user).balance, D("200000.00"))
        self.assertEqual(fund_balance(), D("300000.00"))

    def test_nobody_is_paid_when_the_fund_is_empty(self):
        user = self.new_customer()
        self.assertIsNone(self.grant(user))
        self.assertFalse(WelcomeBonus.objects.exists())
        self.assertEqual(Account.objects.get(user=user).balance, D("0.00"))

    def test_nobody_is_paid_when_the_fund_is_smaller_than_the_bonus(self):
        self.fund("100000")
        self.assertIsNone(self.grant(self.new_customer()))
        self.assertEqual(fund_balance(), D("100000.00"))

    def test_the_fund_never_goes_below_zero(self):
        self.fund("300000")                         # enough for one 200,000 bonus, not two
        first, second = self.new_customer(), self.new_customer()
        self.assertIsNotNone(self.grant(first))
        self.assertIsNone(self.grant(second))
        self.assertEqual(fund_balance(), D("100000.00"))
        self.assertEqual(WelcomeBonus.objects.count(), 1)

    def test_pending_or_rejected_money_does_not_fund_bonuses(self):
        self.record("500000")                       # recorded but never verified
        self.assertIsNone(self.grant(self.new_customer()))

    def test_a_customer_is_paid_only_once(self):
        self.fund("900000")
        user = self.new_customer()
        self.assertIsNotNone(self.grant(user))
        self.assertIsNone(self.grant(user))
        self.assertEqual(fund_balance(), D("700000.00"))

    def test_old_budget_setting_still_works_while_the_fund_is_off(self):
        with override_settings(WELCOME_BONUS_USE_FUND=False, WELCOME_BONUS_BUDGET="500000"):
            bonus = self.grant(self.new_customer())
        self.assertIsNotNone(bonus)
        self.assertFalse(bonus.paid_from_fund)
        self.assertEqual(fund_balance(), D("0.00"))     # the fund was not touched


# ============================================================================================ ledger posting

@override_settings(**FUND_ON)
class BonusPostingTests(CustomerMixin, FundBase):
    def test_a_fund_bonus_is_charged_to_the_fund_not_to_expense(self):
        self.fund("500000")
        self.grant(self.new_customer())
        post_pending()
        self.assertEqual(account_balance("2400"), D("300000.00"))     # 500,000 in, 200,000 out
        self.assertEqual(account_balance("2300"), D("200000.00"))     # the customer's balance Klosa now owes
        self.assertEqual(account_balance("5200"), D("0.00"))          # nothing hit the profit-and-loss expense
        self.assertTrue(fund_ledger_check()["ok"])

    def test_a_bonus_paid_without_the_fund_still_posts_as_expense(self):
        with override_settings(WELCOME_BONUS_USE_FUND=False, WELCOME_BONUS_BUDGET="500000"):
            self.grant(self.new_customer())
        post_pending()
        self.assertEqual(account_balance("5200"), D("-200000.00"))    # a debit balance
        self.assertEqual(account_balance("2400"), D("0.00"))

    def test_posting_twice_does_not_double_count(self):
        self.fund("500000")
        self.grant(self.new_customer())
        post_pending()
        post_pending()
        self.assertEqual(account_balance("2400"), D("300000.00"))

    def test_the_ledger_check_agrees_before_posting_catches_up(self):
        self.fund("500000")
        self.grant(self.new_customer())            # paid, but not posted to the ledger yet
        self.assertTrue(fund_ledger_check()["ok"])
        self.assertEqual(fund_balance(), D("300000.00"))


# ============================================================================================ staff only

class StaffOnlyPageTests(FundBase):
    def setUp(self):
        self.url = reverse("funding:bonus_fund")

    def test_anonymous_visitors_are_sent_to_log_in(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("next=", response["Location"])         # sent to log in, then back here

    def test_staff_without_the_permission_are_refused(self):
        self.client.force_login(make_user("nobody", staff=True))
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_a_contributor_cannot_open_the_page(self):
        self.client.force_login(self.investor_user)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_a_non_staff_user_is_refused_even_with_the_permission(self):
        user = make_user("sneaky", "view_bonusfundcontribution", staff=False)
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_staff_with_the_permission_can_open_it(self):
        self.client.force_login(self.recorder)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Welcome bonus fund")

    def test_staff_can_record_and_a_different_person_can_verify(self):
        self.client.force_login(self.recorder)
        response = self.client.post(self.url, {
            "action": "record", "source_type": "investor", "investor": self.investor.pk, "amount": "250000",
            "received_on": timezone.localdate().isoformat(), "note": "first top-up"})
        self.assertEqual(response.status_code, 302)
        contribution = BonusFundContribution.objects.get()
        self.assertEqual(contribution.status, "pending")

        self.client.force_login(self.verifier)
        self.client.post(self.url, {"action": "verify", "contribution": contribution.pk})
        contribution.refresh_from_db()
        self.assertEqual(contribution.status, "verified")
        self.assertEqual(fund_balance(), D("250000.00"))

    def test_the_recorder_cannot_verify_through_the_page_either(self):
        both = make_user("both2", "add_bonusfundcontribution", "verify_bonusfundcontribution",
                         "view_bonusfundcontribution", staff=True)
        c = self.record(by=both)
        self.client.force_login(both)
        self.client.post(self.url, {"action": "verify", "contribution": c.pk})
        c.refresh_from_db()
        self.assertEqual(c.status, "pending")

    def test_there_is_no_contributor_page(self):
        with self.assertRaises(NoReverseMatch):
            reverse("funding:my_bonus_fund")
