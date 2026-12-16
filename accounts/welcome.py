"""Decides whether to show the one-time welcome popup on the home page (accounts/welcome.py)."""
from datetime import timedelta

from django.urls import NoReverseMatch, reverse
from django.utils import timezone

NEW_USER_DAYS = 14


def welcome_hint(user, account, *, has_beneficiary, has_card, now=None):
    """Return the popup's data, or None when it should not be shown at all.

    Shown only for customers (not staff) with an account, who joined within NEW_USER_DAYS and
    still have at least one setup step left.
    """
    if account is None or user.is_staff:
        return None
    now = now or timezone.now()
    if user.date_joined < now - timedelta(days=NEW_USER_DAYS):
        return None
    steps = [
        {"label": "Set your transaction PIN", "done": bool(account.pin_hash)},
        {"label": "Add a beneficiary", "done": bool(has_beneficiary)},
        {"label": "Get a card", "done": bool(has_card)},
    ]
    if all(s["done"] for s in steps):
        return None
    try:
        cta_url = reverse("accounts:onboarding")
    except NoReverseMatch:
        cta_url = ""
    return {"steps": steps, "cta_url": cta_url, "remaining": sum(not s["done"] for s in steps)}
