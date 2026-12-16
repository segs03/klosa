"""Name and ID gate for ordering a card and for the credit facility (accounts/verification.py)."""
from collections import namedtuple
from functools import wraps

from django.contrib import messages
from django.core.exceptions import ObjectDoesNotExist
from django.shortcuts import redirect
from django.urls import reverse

# A customer must have a name on file. It counts if all REQUIRED_NAME_FIELDS are filled on the profile
# or, when ACCEPT_KYC_LEGAL_NAME is True, if their verified ID carries a legal name. Phone signups often
# have an empty profile name, so this stops verified customers being locked out. Set it to False to
# insist on the profile name. Drop "last_name" if you only collect a first name.
REQUIRED_NAME_FIELDS = ("first_name", "last_name")
ACCEPT_KYC_LEGAL_NAME = True
MIN_KYC_TIER = 1                      # kyc_tier 1 is Tier 2: a face check, one government ID and a verified email

Problem = namedtuple("Problem", "kind message url")


def _has_name(user):
    if all((getattr(user, f, "") or "").strip() for f in REQUIRED_NAME_FIELDS):
        return True
    if ACCEPT_KYC_LEGAL_NAME:
        try:
            return bool((user.verified_identity.source_application.legal_name or "").strip())
        except (ObjectDoesNotExist, AttributeError):
            pass
    return False


def _missing_steps(user, account):
    """What Tier 2 still lacks, in plain words. Empty when it cannot tell (the generic message is used)."""
    try:
        from . import tiers
        types = tiers.verified_types(user)
        steps = []
        if not tiers.face_ok(user, account):
            steps.append("a face check")
        if not tiers.has_primary_id(types):
            steps.append("your ID (NIN, passport or licence)")
        if not tiers.email_ok(user):
            steps.append("your email")
        return steps
    except Exception:                                   # a wording helper must never break the gate
        return []


def identity_problem(user, account):
    """None when the customer may order a card / use credit, else a Problem saying what to fix first."""
    if account is None or (getattr(account, "kyc_tier", 0) or 0) < MIN_KYC_TIER:
        missing = _missing_steps(user, account) if account is not None else []
        message = ("Finish your verification first: " + ", ".join(missing) + ".") if missing \
            else "Verify your ID first."
        return Problem("id", message, reverse("accounts:verify_hub"))
    if not _has_name(user):
        return Problem("name", "Add your full name to your profile first.", reverse("accounts:profile"))
    return None


def _account_for(user):
    from .models import Account
    return Account.objects.filter(user=user).first()


def verified_customer_required(view):
    """Put under @login_required. Sends the customer to the page that fixes what is missing."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        problem = identity_problem(request.user, _account_for(request.user))
        if problem:
            messages.warning(request, problem.message)
            return redirect(problem.url)
        return view(request, *args, **kwargs)
    return wrapper
