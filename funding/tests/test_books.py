"""Tests for the books, the investor statement, the health check, notice expiry and the view fixes."""
import datetime
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from funding.accounting import add_journal_line, post_journal_entry
from funding.allocation import post_allocation_to_capital
from funding.contributor import confirm_received, create_intent, expire_stale_intents, verify_contribution
from funding.models import (CapitalContribution, ContributionIntent, InvestorCapitalEntry, JournalEntry, JournalLine,
                            LedgerAccount)
from funding.reports import (account_balance, build_statement, build_trial_balance, csv_safe, investor_ledger_checks,
                             investor_statement, period_result, result_from_trial_balance, trial_balance)
from funding.reversal import reverse_journal_entry
from .helpers import FundingBase, staff_with

D = Decimal


def login(user):
    c = Client()
    c.login(username=user.username, password="test-password-123")
    return c


class _Entry:
    def __init__(self, entry_type, amount):
        self.entry_type, self.amount = entry_type, D(amount)


class PureLogicTests(SimpleTestCase):
    def test_trial_balance_nets_each_account_and_balances(self):
        tb = build_trial_balance([
            {"code": "1000", "name": "Cash", "type": "asset", "debit": D("150.00"), "credit": D("50.00")},
            {"code": "2000", "name": "Capital", "type": "liability", "debit": D("0.00"), "credit": D("100.00")}])
        self.assertEqual(tb["rows"][0]["balance_debit"], D("100.00"))
        self.assertEqual(tb["rows"][1]["balance_credit"], D("100.00"))
        self.assertTrue(tb["balanced"])

    def test_trial_balance_says_so_when_it_does_not_balance(self):
        tb = build_trial_balance([{"code": "1000", "name": "Cash", "type": "asset", "debit": D("10.00"), "credit": D("0.00")}])
        self.assertFalse(tb["balanced"])

    def test_result_is_income_minus_expenses(self):
        tb = build_trial_balance([
            {"code": "4100", "name": "Fees", "type": "income", "debit": D("0.00"), "credit": D("1000.00")},
            {"code": "5200", "name": "Bonus", "type": "expense", "debit": D("300.00"), "credit": D("0.00")},
            {"code": "1000", "name": "Cash", "type": "asset", "debit": D("700.00"), "credit": D("0.00")}])
        self.assertEqual(result_from_trial_balance(tb), {"income": D("1000.00"), "expenses": D("300.00"), "result": D("700.00")})

    def test_statement_runs_balances_and_opens_where_the_last_one_ended(self):
        before = [_Entry("contribution", "1000.00")]
        inside = [_Entry("retained_profit", "100.00"), _Entry("reinvestment", "100.00"), _Entry("loss", "50.00")]
        s = build_statement(before, inside)
        self.assertEqual((s["opening_capital"], s["opening_retained"]), (D("1000.00"), D("0.00")))
        self.assertEqual([r["capital_after"] for r in s["rows"]], [D("1000.00"), D("1100.00"), D("1050.00")])
        self.assertEqual([r["retained_after"] for r in s["rows"]], [D("100.00"), D("0.00"), D("0.00")])
        self.assertEqual((s["closing_capital"], s["closing_retained"]), (D("1050.00"), D("0.00")))

    def test_a_withdrawal_and_a_payout_reduce_the_right_balances(self):
        s = build_statement([_Entry("contribution", "500.00"), _Entry("retained_profit", "80.00")],
                            [_Entry("withdrawal", "200.00"), _Entry("payout", "80.00")])
        self.assertEqual((s["closing_capital"], s["closing_retained"]), (D("300.00"), D("0.00")))

    def test_csv_text_cannot_run_as_a_formula(self):
        self.assertEqual(csv_safe("=1+1"), "'=1+1")
        self.assertEqual(csv_safe("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(csv_safe("Contribution"), "Contribution")
        self.assertEqual(csv_safe(None), "")


class BooksBase(FundingBase):
    def setUp(self):
        super().setUp()
        self.finance = staff_with("books_finance", "confirm_contributionintent")

    def verified_contribution(self, amount="50000"):
        intent = create_intent(self.investor_user, amount, "bank_transfer")
        confirm_received(intent.pk, self.finance)
        contribution = CapitalContribution.objects.get(reference=intent.reference)
        verify_contribution(contribution.pk, self.admin_user)
        return contribution

    def post_journal(self, reference, lines):
        entry = JournalEntry.objects.create(reference=reference, period=self.period, description="test", status="draft")
        for key, debit, credit in lines:
            add_journal_line(entry, key, debit, credit, "test")
        return post_journal_entry(entry)


class TrialBalanceTests(BooksBase):
    def test_a_verified_contribution_shows_in_cash_and_investor_capital(self):
        self.verified_contribution("50000")
        tb = trial_balance()
        rows = {r["code"]: r for r in tb["rows"]}
        self.assertEqual(rows["1000"]["balance_debit"], D("50000.00"))
        self.assertEqual(rows["2000"]["balance_credit"], D("50000.00"))
        self.assertTrue(tb["balanced"])

    def test_a_reversed_journal_nets_to_zero(self):
        entry = self.post_journal("T-REV-1", [("cash", 100, 0), ("customer_deposits", 0, 100)])
        reverse_journal_entry(journal_id=entry.pk, reversed_by=self.admin_user, reason="test reversal",
                              effective_date=self.today, reference="T-REV-1-R")
        self.assertTrue(trial_balance()["balanced"])
        self.assertEqual(account_balance("1000"), D("0.00"))
        self.assertEqual(account_balance("2300"), D("0.00"))

    def test_the_period_result_is_income_minus_expenses(self):
        LedgerAccount.objects.get_or_create(code="4100", defaults={"name": "Fee income", "account_type": "income"})
        income = JournalEntry.objects.create(reference="T-INC-1", period=self.period, description="income", status="draft")
        JournalLine.objects.create(entry=income, account=LedgerAccount.objects.get(code="1000"), debit=D("1000.00"))
        JournalLine.objects.create(entry=income, account=LedgerAccount.objects.get(code="4100"), credit=D("1000.00"))
        post_journal_entry(income)
        self.post_journal("T-EXP-1", [("bonus_expense", 300, 0), ("customer_deposits", 0, 300)])
        self.assertEqual(period_result(self.period), {"income": D("1000.00"), "expenses": D("300.00"), "result": D("700.00")})


class InvestorLedgerTests(BooksBase):
    def test_capital_agrees_with_the_ledger_after_a_contribution(self):
        self.verified_contribution("50000")
        capital, retained = investor_ledger_checks()
        self.assertTrue(capital["ok"], capital)
        self.assertEqual(capital["ledger"], D("50000.00"))
        self.assertTrue(retained["ok"], retained)

    def test_retained_profit_agrees_with_the_ledger_after_an_allocation(self):
        allocation = self.create_allocation("profit", "2000.00")
        self.approve(allocation)
        post_allocation_to_capital(allocation_id=allocation.pk, posted_by=self.admin_user)
        retained = investor_ledger_checks()[1]
        self.assertTrue(retained["ok"], retained)
        self.assertEqual(retained["ledger"], D("2000.00"))

    def test_a_capital_entry_with_no_matching_journal_is_caught(self):
        contribution = self.verified_contribution("50000")
        entry = InvestorCapitalEntry.objects.get(source_contribution=contribution)
        InvestorCapitalEntry.objects.create(
            investor=self.investor, entry_type="contribution", amount=D("100.00"), effective_date=self.today,
            reference="BAD-1", journal_entry=entry.journal_entry, posted_at=timezone.now())
        capital = investor_ledger_checks()[0]
        self.assertFalse(capital["ok"])
        self.assertEqual(capital["difference"], D("-100.00"))


class InvestorStatementTests(BooksBase):
    def test_a_statement_shows_the_entry_and_the_closing_balance(self):
        self.verified_contribution("50000")
        s = investor_statement(self.investor, self.today.replace(day=1), self.today)
        self.assertEqual(len(s["rows"]), 1)
        self.assertEqual(s["opening_capital"], D("0.00"))
        self.assertEqual(s["closing_capital"], D("50000.00"))

    def test_a_later_statement_opens_with_the_earlier_balance(self):
        self.verified_contribution("50000")
        tomorrow = self.today + datetime.timedelta(days=1)
        s = investor_statement(self.investor, tomorrow, tomorrow)
        self.assertEqual(s["opening_capital"], D("50000.00"))
        self.assertEqual(s["rows"], [])


class HealthCheckTests(BooksBase):
    def run_check(self, *args):
        out = StringIO()
        call_command("funding_health", *args, stdout=out)
        return out.getvalue()

    def test_a_clean_ledger_passes(self):
        self.verified_contribution("50000")
        text = self.run_check("--strict")
        self.assertIn("All checks passed", text)
        self.assertNotIn("PROBLEM", text)

    def test_a_mismatch_fails_in_strict_mode(self):
        contribution = self.verified_contribution("50000")
        entry = InvestorCapitalEntry.objects.get(source_contribution=contribution)
        InvestorCapitalEntry.objects.create(
            investor=self.investor, entry_type="contribution", amount=D("100.00"), effective_date=self.today,
            reference="BAD-2", journal_entry=entry.journal_entry, posted_at=timezone.now())
        self.assertIn("PROBLEM", self.run_check())
        with self.assertRaises(CommandError):
            self.run_check("--strict")


class NoticeExpiryTests(BooksBase):
    def test_notices_past_their_time_expire_and_others_do_not(self):
        late = create_intent(self.investor_user, "20000", "bank_transfer")
        fresh = create_intent(self.investor_user, "30000", "bank_transfer")
        ContributionIntent.objects.filter(pk=late.pk).update(expires_at=timezone.now() - datetime.timedelta(hours=1))
        self.assertEqual(expire_stale_intents(), 1)
        late.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual((late.status, fresh.status), ("expired", "pending"))
        self.assertEqual(expire_stale_intents(), 0)

    def test_the_command_reports_how_many_it_expired(self):
        late = create_intent(self.investor_user, "20000", "bank_transfer")
        ContributionIntent.objects.filter(pk=late.pk).update(expires_at=timezone.now() - datetime.timedelta(hours=1))
        out = StringIO()
        call_command("expire_intents", stdout=out)
        self.assertIn("expired: 1", out.getvalue())


class ScreenTests(BooksBase):
    def test_books_need_permission(self):
        nobody = staff_with("books_nobody")
        self.assertEqual(login(nobody).get(reverse("funding:books")).status_code, 403)

    def test_books_open_for_staff_who_may_view_journals(self):
        viewer = staff_with("books_viewer", "view_journalentry")
        self.verified_contribution("50000")
        response = login(viewer).get(reverse("funding:books"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Trial balance")
        self.assertContains(response, "Balanced")

    def test_the_statement_is_for_investors_only(self):
        self.assertEqual(login(self.finance).get(reverse("funding:my_statement")).status_code, 404)

    def test_the_statement_shows_on_screen(self):
        self.verified_contribution("50000")
        response = login(self.investor_user).get(reverse("funding:my_statement"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "50,000.00")

    def test_the_csv_download_has_a_header_and_closing_balance(self):
        self.verified_contribution("50000")
        response = login(self.investor_user).get(reverse("funding:my_statement"), {"csv": "1"})
        self.assertEqual(response["Content-Type"], "text/csv")
        body = response.content.decode()
        self.assertTrue(body.startswith("Date,Type,Reference,Description"))
        self.assertIn("Closing balance", body)

    def test_the_csv_does_not_let_text_run_as_a_formula(self):
        contribution = self.verified_contribution("50000")
        InvestorCapitalEntry.objects.filter(source_contribution=contribution).update(description="=HYPERLINK(\"http://x\")")
        body = login(self.investor_user).get(reverse("funding:my_statement"), {"csv": "1"}).content.decode()
        self.assertIn("'=HYPERLINK", body)
        self.assertNotIn(",=HYPERLINK", body)


class ViewFixTests(FundingBase):
    """These screens used to call an undefined helper, so any error on them became a server error."""

    def setUp(self):
        super().setUp()
        self.manager = staff_with("period_manager", "view_fundingperiod", "review_fundingperiod",
                                  "close_fundingperiod", "reopen_fundingperiod", "propose_investorallocation")

    def test_closing_a_period_that_is_not_in_review_shows_a_message(self):
        response = login(self.manager).post(reverse("funding:close_period", args=[self.period.pk]))
        self.assertEqual(response.status_code, 302)

    def test_reviewing_a_period_twice_shows_a_message(self):
        client = login(self.manager)
        client.post(reverse("funding:review_period", args=[self.period.pk]))
        self.assertEqual(client.post(reverse("funding:review_period", args=[self.period.pk])).status_code, 302)

    def test_reopening_a_period_that_is_not_closed_shows_a_message(self):
        response = login(self.manager).post(reverse("funding:reopen_period", args=[self.period.pk]),
                                            {"reason": "a proper reason"})
        self.assertEqual(response.status_code, 200)

    def test_a_bad_result_on_the_allocations_screen_shows_a_message(self):
        self.set_period("review")
        response = login(self.manager).post(reverse("funding:allocations", args=[self.period.pk]),
                                            {"action": "propose", "result": "abc"})
        self.assertEqual(response.status_code, 200)

    def test_the_new_period_form_is_pre_filled(self):
        response = login(self.manager).get(reverse("funding:periods"))
        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.context["default_start"], self.period.end_date)
        self.assertGreaterEqual(response.context["default_end"], response.context["default_start"])
