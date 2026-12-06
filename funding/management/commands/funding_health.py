from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db.models import DecimalField, F, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from funding.models import CapitalContribution, ContributionIntent, FundingPeriod, JournalEntry
from funding.reports import COUNTED, investor_ledger_checks, trial_balance

ZERO = Decimal("0.00")
MONEY = DecimalField(max_digits=15, decimal_places=2)


class Command(BaseCommand):
    help = "Check that the funding books are consistent. Run it daily, and before closing a period."

    def add_arguments(self, parser):
        parser.add_argument("--strict", action="store_true", help="exit with an error if any check fails")

    def handle(self, *args, strict=False, **opts):
        now = timezone.now()
        problems = []

        def ok(text):
            self.stdout.write(f"OK       {text}")

        def fail(text):
            problems.append(text)
            self.stdout.write(f"PROBLEM  {text}")

        def warn(text):
            self.stdout.write(f"WARNING  {text}")

        tb = trial_balance()
        if tb["balanced"]:
            ok(f"The trial balance balances (debits and credits are both {tb['total_debit']:,.2f}).")
        else:
            fail(f"The trial balance does not balance: debits {tb['total_debit']:,.2f}, credits {tb['total_credit']:,.2f}.")

        unbalanced = (JournalEntry.objects.filter(status__in=COUNTED)
                      .annotate(d=Coalesce(Sum("lines__debit"), Value(ZERO), output_field=MONEY),
                                c=Coalesce(Sum("lines__credit"), Value(ZERO), output_field=MONEY))
                      .exclude(d=F("c")).count())
        ok("Every posted journal balances.") if not unbalanced else fail(f"{unbalanced} posted journal(s) do not balance.")

        for check in investor_ledger_checks():
            if check["ok"]:
                ok(f"{check['name']}: the investors' records agree with the ledger ({check['ledger']:,.2f}).")
            else:
                fail(f"{check['name']}: ledger {check['ledger']:,.2f}, investors {check['investors']:,.2f}, "
                     f"difference {check['difference']:,.2f}.")

        drafts = JournalEntry.objects.filter(status="draft", created_at__lt=now - timedelta(hours=1)).count()
        ok("No journals are stuck in draft.") if not drafts else fail(f"{drafts} journal(s) have been in draft for over an hour.")

        orphans = CapitalContribution.objects.filter(verified=True, source_type="investor", capital_entry__isnull=True).count()
        ok("Every verified investor contribution has a capital entry.") if not orphans else fail(
            f"{orphans} verified investor contribution(s) have no capital entry.")

        waiting = CapitalContribution.objects.filter(verified=False, received_at__lt=now - timedelta(days=7)).count()
        if waiting:
            warn(f"{waiting} contribution(s) have waited over 7 days for a second person to verify them.")

        stale = ContributionIntent.objects.filter(status="pending", expires_at__lt=now).count()
        if stale:
            warn(f"{stale} deposit notice(s) have run out of time. Run: python manage.py expire_intents")

        today = timezone.localdate()
        if not FundingPeriod.objects.filter(start_date__lte=today, end_date__gte=today, status="open").exists():
            warn("No open funding period covers today, so new money movements cannot be posted to the ledger.")

        if problems:
            self.stdout.write(f"\n{len(problems)} problem(s) found.")
            if strict:
                raise CommandError(f"{len(problems)} funding check(s) failed.")
        else:
            self.stdout.write("\nAll checks passed.")
