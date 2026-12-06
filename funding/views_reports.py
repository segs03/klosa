import csv
import datetime

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from .models import FundingPeriod, Investor
from .reports import csv_safe, investor_ledger_checks, investor_statement, period_result, trial_balance
from .security import need


@login_required
def books(request):
    """Trial balance, the period result and the investor-ledger checks, for staff who may view journals."""
    need(request.user, "funding.view_journalentry")
    periods = list(FundingPeriod.objects.order_by("-start_date"))
    raw = request.GET.get("period", "")
    selected = next((p for p in periods if raw.isdigit() and p.pk == int(raw)), None)
    return render(request, "funding/books.html", {
        "periods": periods, "selected": selected,
        "tb": trial_balance(period=selected),
        "result": period_result(selected) if selected else None,
        "checks": investor_ledger_checks(),
    })


def _date(value, default):
    try:
        return datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        return default


@login_required
def my_statement(request):
    """An investor's own statement for a date range, on screen or as a CSV file."""
    investor = Investor.objects.filter(user=request.user, is_active=True).first()
    if investor is None:
        raise Http404
    today = timezone.localdate()
    start = _date(request.GET.get("start"), today.replace(month=1, day=1))
    end = _date(request.GET.get("end"), today)
    if end < start:
        start, end = end, start
    statement = investor_statement(investor, start, end)

    if request.GET.get("csv"):
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="klosa-statement-{start}-{end}.csv"'
        out = csv.writer(response)
        out.writerow(["Date", "Type", "Reference", "Description", "Capital change", "Retained profit change",
                      "Capital balance", "Retained profit balance"])
        out.writerow([start, "Opening balance", "", "", "", "", statement["opening_capital"], statement["opening_retained"]])
        for r in statement["rows"]:
            e = r["entry"]
            out.writerow([e.effective_date, e.get_entry_type_display(), csv_safe(e.reference), csv_safe(e.description),
                          r["capital_change"], r["retained_change"], r["capital_after"], r["retained_after"]])
        out.writerow([end, "Closing balance", "", "", "", "", statement["closing_capital"], statement["closing_retained"]])
        return response

    return render(request, "funding/statement.html", {
        "investor": investor, "start": start, "end": end, "s": statement})
