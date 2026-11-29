from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from face_auth.models import FaceSession

from .kyc_services import OPEN, verified_types
from .models import Account, KYCApplication
from .services import TIER_LIMITS
from .tiers import address_ok, email_ok, face_ok, has_primary_id, refresh_tier, tier_text


@login_required
def upgrade(request):
    user = request.user
    acc = get_object_or_404(Account, user=user)
    types = verified_types(user)
    face = face_ok(user, acc)
    has_id = has_primary_id(types)                     # a NIN, passport or licence opens Tier 2
    email = email_ok(user)                             # always True while the email rule is switched off
    has_bvn = "bvn" in types                           # BVN and address open Tier 3
    has_address = address_ok(user)                     # always True while the address rule is switched off

    # A manual ID (NIN, passport, licence) waits for a staff member, who compares the photo with the face check.
    waiting = (not has_id
               and KYCApplication.objects.filter(user=user, status__in=OPEN).exclude(document_type="bvn").exists())
    face_sent = FaceSession.objects.filter(user=user, purpose="upgrade", status__in=("review", "passed")).exists()
    enrolled = bool(getattr(user, "face_enrollment", None))

    # The next thing to do, in the order the customer should do it.
    if not face:
        nxt = ("Do the face check", reverse("face_auth:begin", args=["upgrade" if enrolled else "signup"]))
    elif waiting and not face_sent:
        nxt = ("Do the face check so we can confirm your ID", reverse("face_auth:begin", args=["upgrade"]))
    elif waiting:
        nxt = ("Your ID is being reviewed", reverse("accounts:verify"))
    elif not has_id:
        nxt = ("Verify an ID (NIN, passport or driver's licence)", reverse("accounts:verify"))
    elif not email:
        nxt = ("Verify your email", reverse("accounts:email"))
    elif not has_bvn:
        nxt = ("Verify your BVN", reverse("accounts:verify"))
    elif not has_address:
        nxt = ("Add your address", reverse("accounts:address"))
    else:
        nxt = None

    rows = [{"n": n, "need": need, "gives": gives, "single": TIER_LIMITS[n - 1]["single"],
             "daily": TIER_LIMITS[n - 1]["daily"], "reached": acc.tier >= n, "current": acc.tier == n}
            for n, need, gives in tier_text()]
    checks = [("Phone", True), ("Face check", face), ("ID", has_id), ("Email", email),
              ("BVN", has_bvn), ("Address", has_address)]
    return render(request, "accounts/upgrade.html", {"acc": acc, "rows": rows, "nxt": nxt, "checks": checks})


@login_required
@require_POST
def recheck(request):
    acc = refresh_tier(request.user)
    if acc:
        messages.success(request, f"You are on Tier {acc.tier}.")
    return redirect("accounts:upgrade")
