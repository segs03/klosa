"""The welcome bonus fund: money contributed only to pay welcome bonuses.

Ledger (account 2400, "Welcome bonus fund"):
  money in from an investor in the funding app   Dr 1000 Operating cash     / Cr 2400
  money in from company capital                  Dr 2100 Company capital    / Cr 2400   (a transfer, cash is already in)
  each welcome bonus paid from the fund          Dr 2400                    / Cr 2300 Customer deposits   (see posting.py)

The spendable balance is worked out from the source records (verified contributions minus bonuses paid from the
fund), not from the ledger, because ledger posting runs a little later than the payout. fund_ledger_check() then
proves the two agree.
"""
import uuid
from datetime import datetime, time
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from backoffice.audit import log as audit_log

from .accounting import add_journal_line, get_open_period, post_journal_entry
from .models import BonusFundContribution, Investor, JournalEntry, LedgerAccount, LedgerPosting
from .reports import account_balance
from .security import need

ZERO = Decimal("0.00")
MAX_AMOUNT = Decimal("1000000000000")   # ₦1 trillion, well inside the 15-digit column


def _clean_amount(value):
    try:
        amount = Decimal(str(value).strip()).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError("Enter a valid amount.")
    if not amount.is_finite() or amount <= ZERO:
        raise ValidationError("Amount must be greater than zero.")
    if amount > MAX_AMOUNT:
        raise ValidationError("That amount is too large.")
    return amount


def _sum(qs):
    return qs.aggregate(t=Sum("amount"))["t"] or ZERO


# ------------------------------------------------------------------------------------------------ balances

def fund_received():
    return _sum(BonusFundContribution.objects.filter(status="verified"))


def _fund_bonuses():
    from accounts.models import WelcomeBonus      # imported here to keep the apps independent at load time
    return WelcomeBonus.objects.filter(paid_from_fund=True)


def fund_spent():
    return _sum(_fund_bonuses())


def fund_balance():
    """What can still be paid out as welcome bonuses."""
    return fund_received() - fund_spent()


def fund_summary():
    received_company = _sum(BonusFundContribution.objects.filter(status="verified", source_type="company"))
    received_investors = _sum(BonusFundContribution.objects.filter(status="verified", source_type="investor"))
    spent = fund_spent()
    return {
        "received_company": received_company,
        "received_investors": received_investors,
        "received": received_company + received_investors,
        "spent": spent,
        "bonuses_paid": _fund_bonuses().count(),
        "remaining": received_company + received_investors - spent,
        "pending": _sum(BonusFundContribution.objects.filter(status="pending")),
    }


def payouts_by_month():
    """Totals only: how many bonuses were paid from the fund each month, and how much. No customer details."""
    return list(_fund_bonuses().annotate(month=TruncMonth("granted_at")).values("month")
                .annotate(count=Count("id"), total=Sum("amount")).order_by("-month"))


def fund_ledger_check():
    """Account 2400 must equal verified contributions minus the fund bonuses that have been posted so far."""
    posted = LedgerPosting.objects.filter(source_type="bonus_fund", entry__isnull=False).values("source_id")
    spent_posted = _sum(_fund_bonuses().filter(pk__in=posted))
    expected = fund_received() - spent_posted
    ledger = account_balance("2400")
    return {"name": "Welcome bonus fund (account 2400)", "ledger": ledger, "investors": expected,
            "difference": ledger - expected, "ok": ledger == expected}


# ------------------------------------------------------------------------------------------------ actions

@transaction.atomic
def record_fund_contribution(*, source_type, amount, received_on, note, recorded_by, investor_id=None):
    """Someone records that money has been put aside for the fund. A different person must verify it."""
    need(recorded_by, "funding.add_bonusfundcontribution")
    if source_type not in dict(BonusFundContribution.SOURCE_CHOICES):
        raise ValidationError("Choose where the money comes from.")
    amount = _clean_amount(amount)
    if received_on > timezone.localdate():
        raise ValidationError("The date cannot be in the future.")

    investor = None
    if source_type == "investor":
        try:
            investor = Investor.objects.get(pk=investor_id, is_active=True)
        except (Investor.DoesNotExist, TypeError, ValueError):
            raise ValidationError("Choose an active investor.")
        if investor.user_id == recorded_by.pk:
            raise PermissionDenied("You cannot record your own contribution.")

    contribution = BonusFundContribution.objects.create(
        source_type=source_type, investor=investor, amount=amount,
        reference="BFC" + uuid.uuid4().hex[:10].upper(), note=(note or "").strip()[:200],
        received_at=timezone.make_aware(datetime.combine(received_on, time(12, 0))), recorded_by=recorded_by)
    audit_log(recorded_by, "bonus_fund_recorded", contribution.reference, str(amount))
    return contribution


def _lock_pending(contribution_id):
    try:
        contribution = (BonusFundContribution.objects.select_for_update(of=("self",))
                        .select_related("investor").get(pk=contribution_id))
    except BonusFundContribution.DoesNotExist:
        raise ValidationError("Contribution not found.")
    if contribution.status != "pending":
        raise ValidationError("This contribution was already handled.")
    return contribution


@transaction.atomic
def verify_fund_contribution(*, contribution_id, verified_by):
    """A second person confirms the money. It is posted to the ledger and the fund grows by that amount."""
    need(verified_by, "funding.verify_bonusfundcontribution")
    c = _lock_pending(contribution_id)
    if c.recorded_by_id is None:
        raise ValidationError("This contribution has no recorder on record, so it cannot be verified.")
    if c.recorded_by_id == verified_by.pk:
        raise PermissionDenied("The person who recorded a contribution cannot verify it.")
    if c.investor_id and c.investor.user_id == verified_by.pk:
        raise PermissionDenied("You cannot verify your own contribution.")

    period = get_open_period(timezone.localdate(c.received_at))

    if c.source_type == "company":
        # Moving company capital into the fund must not take more than the company capital that exists.
        if not LedgerAccount.objects.select_for_update().filter(code="2100").first():
            raise ValidationError("Required ledger account is missing: company_capital")
        available = account_balance("2100")
        if available < c.amount:
            raise ValidationError(f"Company capital holds only ₦{available:,.2f}, which is less than this contribution.")
        debit_key = "company_capital"
    else:
        debit_key = "cash"

    # The unique (source_type, source_id) marker is the hard stop against double posting.
    posting, created = LedgerPosting.objects.get_or_create(source_type="bonusfund", source_id=c.pk)
    if not created:
        raise ValidationError("This contribution has already been posted.")

    text = f"Welcome bonus fund {c.reference}"
    journal = JournalEntry.objects.create(reference=f"JRN-{c.reference}", period=period,
                                          description=text[:255], status="draft")
    add_journal_line(journal, debit_key, c.amount, 0, text)
    add_journal_line(journal, "bonus_fund", 0, c.amount, text)
    journal = post_journal_entry(journal)
    posting.entry = journal
    posting.save(update_fields=["entry"])

    c.status, c.decided_by, c.decided_at = "verified", verified_by, timezone.now()
    c.journal_reference = journal.reference
    c.save(update_fields=["status", "decided_by", "decided_at", "journal_reference"])
    audit_log(verified_by, "bonus_fund_verified", c.reference, str(c.amount))
    return c


@transaction.atomic
def reject_fund_contribution(*, contribution_id, rejected_by, reason):
    need(rejected_by, "funding.verify_bonusfundcontribution")
    reason = " ".join((reason or "").split())
    if not reason:
        raise ValidationError("Give a reason.")
    c = _lock_pending(contribution_id)
    c.status, c.decided_by, c.decided_at, c.decision_note = "rejected", rejected_by, timezone.now(), reason[:200]
    c.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
    audit_log(rejected_by, "bonus_fund_rejected", c.reference, reason)
    return c
