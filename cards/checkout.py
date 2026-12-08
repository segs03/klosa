"""Pay with your Klosa credit card from inside the app, in real time.

It goes through the same authorize_purchase() the issuer's webhook uses, so the limit check, the
CardTransaction row, the credit ledger and the "Card purchase" notice all behave exactly like a
purchase made at a shop. Two steps (details, then confirm) and a signed token mean the amount and
merchant cannot be changed between them, and the same checkout can never be charged twice.
The confirm step also needs the customer's transaction PIN, checked before any money moves.
"""
import uuid
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.credit_services import credit_summary
from accounts.models import Account
from accounts.utils import hit
from .models import BankCard, CardTransaction
from .services import authorize_purchase

SALT = "cards.checkout"
MAX_PAY = Decimal("10000000")          # a sanity ceiling per payment; your credit limit is the real one
QUICK = (1000, 2000, 5000, 10000, 20000)
NO_PIN = "Set your transaction PIN first."


def _home():
    return reverse("accounts:home") + "#card"


def _num(obj, key):
    v = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return Decimal("0")


class PayForm(forms.Form):
    amount = forms.CharField(max_length=20)
    merchant = forms.CharField(required=False, max_length=60)

    def clean_amount(self):
        raw = self.cleaned_data["amount"].replace(",", "").replace("₦", "").strip()
        try:
            amt = Decimal(raw)
        except InvalidOperation:
            raise forms.ValidationError("Enter an amount in naira, like 2500 or 2500.50.")
        if not amt.is_finite() or amt <= 0:
            raise forms.ValidationError("Enter an amount above zero.")
        if amt > MAX_PAY:
            raise forms.ValidationError(f"The most you can pay at once is ₦{MAX_PAY:,.0f}.")
        if amt != amt.quantize(Decimal("0.01")):
            raise forms.ValidationError("Use at most 2 decimal places.")
        return amt.quantize(Decimal("0.01"))

    def clean_merchant(self):
        return " ".join(self.cleaned_data["merchant"].split()) or "Online store"


def _pin_problem(account, pin):
    """None when the PIN is right, otherwise the message to show. A wrong attempt is counted and saved on the
    locked account row (3 wrong attempts lock the account), the same way credit repayments check the PIN."""
    pin = (pin or "").strip()
    if not (pin.isdigit() and len(pin) == 4):
        return "Enter your 4-digit transaction PIN."          # not an attempt, so it does not count toward the lock
    with transaction.atomic():
        row = Account.objects.select_for_update().get(pk=account.pk)
        if not row.pin_hash:
            return NO_PIN
        if row.is_locked():
            return "Too many wrong PINs. Your account is locked for a while. Try again later."
        if row.check_pin(pin):
            return None
        return ("Too many wrong PINs. Your account is now locked for a while."
                if row.is_locked() else "Incorrect transaction PIN.")


def _ctx(card, credit, **extra):
    limit, avail = _num(credit, "limit"), _num(credit, "available")
    pct = int(max(0, min(100, avail / limit * 100))) if limit > 0 else 0
    quick = [a for a in QUICK if Decimal(a) <= avail][:4]
    return dict(card=card, credit=credit, available=avail, limit=limit, pct=pct, quick=quick, **extra)


@login_required
def pay(request):
    account = get_object_or_404(Account, user=request.user)
    card = BankCard.objects.filter(account=account, card_type="credit", status="active").first()
    credit = credit_summary(account)
    if card is None or not credit:
        messages.error(request, "You need an active credit card to shop with it.")
        return redirect(_home())
    if not account.pin_hash:                              # a payment needs a PIN, so make one before anything else
        messages.error(request, NO_PIN)
        return redirect("accounts:set_pin")

    def show(stage, form=None, **kw):
        return render(request, "cards/pay.html", _ctx(card, credit, stage=stage, form=form, **kw))

    if request.method != "POST":
        return show("form", PayForm())

    step = request.POST.get("step")
    if step == "pay":
        return _confirm(request, account, card, credit, show)
    if step == "edit":                                   # back from the review screen, values kept
        return show("form", PayForm(initial={"amount": request.POST.get("amount", ""),
                                             "merchant": request.POST.get("merchant", "")}))

    form = PayForm(request.POST)
    if form.is_valid():
        amount, merchant = form.cleaned_data["amount"], form.cleaned_data["merchant"]
        avail = _num(credit, "available")
        if not card.online_enabled:
            form.add_error(None, "Online payments are switched off for this card.")
        elif amount > avail:
            form.add_error("amount", f"You have ₦{avail:,.2f} available to spend.")
        else:
            token = signing.dumps({"u": request.user.pk, "a": str(amount), "m": merchant,
                                   "t": "APP" + uuid.uuid4().hex[:20]}, salt=SALT)
            return show("review", form, token=token, amount=amount, merchant=merchant, after=avail - amount)
    return show("form", form)


def _confirm(request, account, card, credit, show):
    try:
        data = signing.loads(request.POST.get("token", ""), salt=SALT, max_age=900)
        if data["u"] != request.user.pk:
            raise signing.BadSignature("wrong user")
    except (signing.BadSignature, KeyError, TypeError):
        messages.error(request, "That checkout expired. Please start again.")
        return redirect("cards:pay")
    problem = _pin_problem(account, request.POST.get("pin", ""))
    if problem:
        # stay on the review screen with the same signed checkout, so the customer can just try again
        amount = Decimal(data["a"])
        return show("review", PayForm(), token=request.POST.get("token", ""), amount=amount, merchant=data["m"],
                    after=_num(credit, "available") - amount, pin_error=problem)
    if hit(f"cardpay:{request.user.pk}", 20, 3600):
        messages.error(request, "Too many payments. Try again later.")
        return redirect("cards:pay")
    ok, why = authorize_purchase(card, data["a"], data["t"], data["m"], "online")   # safe to repeat with the same id
    if not ok:
        request.session[f"cardpay:{data['t']}"] = why
    return redirect("cards:pay_result", tx=data["t"])


@login_required
def pay_result(request, tx):
    account = get_object_or_404(Account, user=request.user)
    row = get_object_or_404(CardTransaction, provider_transaction_id=tx, card__account=account)
    approved = row.status in ("authorized", "settled")
    reason = "" if approved else request.session.pop(f"cardpay:{tx}", "")
    credit = credit_summary(account)
    return render(request, "cards/pay_result.html", {
        "row": row, "approved": approved, "reason": reason or "The payment was not approved.",
        "available": _num(credit, "available"), "credit": credit})
