"""Read-only reports on the funding ledger: trial balance, period result, investor statement, and the checks
that tie the investor sub-ledger to the general ledger.

Reversals: reversing a journal leaves the original with its lines and moves it to status "reversed", and the
reversal itself is a separate "posted" journal with the opposite lines. Both have to be counted, otherwise the
books would show only the reversal. Every report here therefore counts BOTH statuses (COUNTED).
"""
from decimal import Decimal

from django.db.models import Sum

from .models import InvestorCapitalEntry, JournalLine

ZERO = Decimal("0.00")
COUNTED = ("posted", "reversed")

CAPITAL_PLUS = {"contribution", "reinvestment"}
CAPITAL_MINUS = {"withdrawal", "loss"}
RETAINED_PLUS = {"retained_profit"}
RETAINED_MINUS = {"payout", "reinvestment"}


# ---------------------------------------------------------------------------------------------- ledger totals

def _lines(period=None, through_period=None):
    lines = JournalLine.objects.filter(entry__status__in=COUNTED)
    if period is not None:
        lines = lines.filter(entry__period=period)
    if through_period is not None:
        lines = lines.filter(entry__period__end_date__lte=through_period.end_date)
    return lines


def account_balance(code, *, period=None, through_period=None):
    """Credit minus debit on one ledger account (positive means a credit balance)."""
    totals = _lines(period, through_period).filter(account__code=code).aggregate(d=Sum("debit"), c=Sum("credit"))
    return (totals["c"] or ZERO) - (totals["d"] or ZERO)


def build_trial_balance(accounts):
    """accounts: dicts with code, name, type, debit, credit. Each account shows its net balance on one side."""
    rows, total_debit, total_credit = [], ZERO, ZERO
    for a in accounts:
        net = a["debit"] - a["credit"]
        balance_debit = net if net > ZERO else ZERO
        balance_credit = -net if net < ZERO else ZERO
        rows.append({**a, "balance_debit": balance_debit, "balance_credit": balance_credit})
        total_debit += balance_debit
        total_credit += balance_credit
    return {"rows": rows, "total_debit": total_debit, "total_credit": total_credit,
            "balanced": total_debit == total_credit}


def trial_balance(period=None, through_period=None):
    grouped = (_lines(period, through_period)
               .values("account__code", "account__name", "account__account_type")
               .annotate(d=Sum("debit"), c=Sum("credit")).order_by("account__code"))
    return build_trial_balance([
        {"code": r["account__code"], "name": r["account__name"], "type": r["account__account_type"],
         "debit": r["d"] or ZERO, "credit": r["c"] or ZERO} for r in grouped])


def result_from_trial_balance(tb):
    income = expenses = ZERO
    for r in tb["rows"]:
        if r["type"] == "income":
            income += r["balance_credit"] - r["balance_debit"]
        elif r["type"] == "expense":
            expenses += r["balance_debit"] - r["balance_credit"]
    return {"income": income, "expenses": expenses, "result": income - expenses}


def period_result(period):
    """What the ledger itself says the period earned: income minus expenses. A reference for the approved
    figure that is entered when profit or loss is allocated; it is never used automatically."""
    return result_from_trial_balance(trial_balance(period=period))


# ------------------------------------------------------------------------ investor ledger against the books

def _entry_total(types):
    total = InvestorCapitalEntry.objects.filter(posted_at__isnull=False, entry_type__in=types).aggregate(t=Sum("amount"))["t"]
    return total or ZERO


def investor_ledger_checks():
    """The investors' own records must agree with the general ledger, to the kobo."""
    pairs = (
        ("Investor capital (account 2000)", "2000",
         _entry_total(CAPITAL_PLUS) - _entry_total(CAPITAL_MINUS)),
        ("Investor retained profit (account 2200)", "2200",
         _entry_total(RETAINED_PLUS) - _entry_total(RETAINED_MINUS)),
    )
    checks = []
    for name, code, investors in pairs:
        ledger = account_balance(code)
        checks.append({"name": name, "ledger": ledger, "investors": investors,
                       "difference": ledger - investors, "ok": ledger == investors})
    return checks


# --------------------------------------------------------------------------------------- investor statement

def _changes(entry_type, amount):
    capital = amount if entry_type in CAPITAL_PLUS else (-amount if entry_type in CAPITAL_MINUS else ZERO)
    retained = amount if entry_type in RETAINED_PLUS else (-amount if entry_type in RETAINED_MINUS else ZERO)
    return capital, retained


def build_statement(before, inside):
    """before / inside: capital entries in order. Returns opening, a running balance per row, and closing."""
    capital = retained = ZERO
    for e in before:
        c, r = _changes(e.entry_type, e.amount)
        capital += c
        retained += r
    opening_capital, opening_retained = capital, retained
    rows = []
    for e in inside:
        c, r = _changes(e.entry_type, e.amount)
        capital += c
        retained += r
        rows.append({"entry": e, "capital_change": c, "retained_change": r,
                     "capital_after": capital, "retained_after": retained})
    return {"opening_capital": opening_capital, "opening_retained": opening_retained, "rows": rows,
            "closing_capital": capital, "closing_retained": retained}


def investor_statement(investor, start, end):
    entries = list(InvestorCapitalEntry.objects.filter(investor=investor, posted_at__isnull=False, effective_date__lte=end)
                   .order_by("effective_date", "created_at", "pk"))
    return build_statement([e for e in entries if e.effective_date < start],
                           [e for e in entries if e.effective_date >= start])


def csv_safe(value):
    """Stop a spreadsheet from running text as a formula. Use it on text cells only, never on numbers."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
