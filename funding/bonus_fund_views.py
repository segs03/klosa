from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .bonus_fund import (
    fund_ledger_check,
    fund_summary,
    payouts_by_month,
    record_fund_contribution,
    reject_fund_contribution,
    verify_fund_contribution,
)
from .models import BonusFundContribution, Investor


def _problem(error):
    if isinstance(error, ValueError):
        return "Bad request."
    if isinstance(error, ValidationError):
        return error.messages[0]
    return str(error) or "Not allowed."


class FundContributionForm(forms.Form):
    source_type = forms.ChoiceField(choices=BonusFundContribution.SOURCE_CHOICES, label="Source")
    investor = forms.ModelChoiceField(queryset=Investor.objects.filter(is_active=True).order_by("legal_name"),
                                      required=False, label="Investor (funding app only)")
    amount = forms.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal("0.01"), label="Amount (₦)")
    received_on = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}), label="Date received")
    note = forms.CharField(max_length=200, required=False, label="Note")

    def clean(self):
        data = super().clean()
        if data.get("source_type") == "investor" and not data.get("investor"):
            self.add_error("investor", "Choose the investor who is funding this.")
        if data.get("source_type") == "company":
            data["investor"] = None
        return data


@login_required
@permission_required("funding.view_bonusfundcontribution", raise_exception=True)
@require_http_methods(["GET", "POST"])
def bonus_fund_view(request):
    if not request.user.is_staff:            # only Klosa staff may see or use the bonus fund
        raise PermissionDenied("This page is for Klosa staff.")
    form = FundContributionForm(initial={"received_on": timezone.localdate()})

    if request.method == "POST":
        action = request.POST.get("action", "")
        try:
            if action == "record":
                form = FundContributionForm(request.POST)
                if form.is_valid():
                    d = form.cleaned_data
                    c = record_fund_contribution(
                        source_type=d["source_type"], amount=d["amount"], received_on=d["received_on"], note=d["note"],
                        recorded_by=request.user, investor_id=d["investor"].pk if d["investor"] else None)
                    messages.success(request, f"{c.reference} recorded. A different person must verify it.")
                    return redirect("funding:bonus_fund")
            elif action in {"verify", "reject"}:
                contribution_id = int(request.POST.get("contribution", ""))
                if action == "verify":
                    verify_fund_contribution(contribution_id=contribution_id, verified_by=request.user)
                    messages.success(request, "Verified. The bonus fund has increased.")
                else:
                    reject_fund_contribution(contribution_id=contribution_id, rejected_by=request.user,
                                             reason=request.POST.get("reason", ""))
                    messages.success(request, "Contribution rejected.")
                return redirect("funding:bonus_fund")
            else:
                raise ValidationError("Unknown action.")
        except (ValidationError, PermissionDenied, ValueError) as error:
            messages.error(request, _problem(error))

    rows = BonusFundContribution.objects.select_related("investor", "recorded_by", "decided_by")
    return render(request, "funding/bonus_fund.html", {
        "summary": fund_summary(),
        "check": fund_ledger_check(),
        "form": form,
        "pending": rows.filter(status="pending"),
        "history": rows.exclude(status="pending")[:50],
        "months": payouts_by_month(),
    })
