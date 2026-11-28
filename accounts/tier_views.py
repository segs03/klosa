from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from face_auth.models import FaceSession

from .kyc_services import OPEN, verified_types
from .models import Account, KYCApplication
from .services import TIER_LIMITS
from .tiers import (address_ok, bvn_required, email_ok, has_primary_id, has_required_ids, refresh_tier,
                    tier_text)


@login_required
def upgrade(request):
    user = request.user
    acc = get_object_or_404(Account, user=user)
    types = verified_types(user)
    has_id = has_primary_id(types)                     # BVN while that is compulsory, otherwise any one ID
    email = email_ok(user)                             # always True while the email rule is switched off
    has_second = has_required_ids(types)               # what Tier 3 needs on top of the first ID
    has_address = address_ok(user)                     # always True while the address rule is switched off
    face = bool(acc.face_verified_at)

    # A manual ID (NIN, passport, licence) waits for a staff member, who compares the photo with the face check.
    waiting = (not has_id and not bvn_required()
               and KYCApplication.objects.filter(user=user, status__in=OPEN).exclude(document_type="bvn").exists())
    face_sent = FaceSession.objects.filter(user=user, purpose="upgrade", status__in=("review", "passed")).exists()

    # The next thing to do, in the order the customer should do it:
    # Tier 2 is an ID and an email, Tier 3 adds a second ID, an address and the face check.
    if not has_id and bvn_required():
        nxt = ("Verify your BVN", reverse("accounts:verify"))
    elif waiting and not face_sent:
        nxt = ("Do the face check so we can confirm your ID", reverse("face_auth:begin", args=["upgrade"]))
    elif waiting:
        nxt = ("Your ID is being reviewed", reverse("accounts:verify"))
    elif not has_id:
        nxt = ("Verify an ID (BVN, NIN, passport or driver's licence)", reverse("accounts:verify"))
    elif not email:
        nxt = ("Verify your email", reverse("accounts:email"))
    elif not has_second:
        nxt = ("Verify one more ID (NIN, passport or licence)" if bvn_required()
               else "Verify a second, different ID", reverse("accounts:verify"))
    elif not has_address:
        nxt = ("Add your address", reverse("accounts:address"))
    elif not face:
        nxt = ("Do the face check", reverse("face_auth:begin", args=["upgrade"]))
    else:
        nxt = None

    rows = [{"n": n, "need": need, "gives": gives, "single": TIER_LIMITS[n - 1]["single"],
             "daily": TIER_LIMITS[n - 1]["daily"], "reached": acc.tier >= n, "current": acc.tier == n}
            for n, need, gives in tier_text()]
    checks = [("Phone", True), ("BVN" if bvn_required() else "ID", has_id), ("Email", email),
              ("One more ID" if bvn_required() else "Second ID", has_second),
              ("Address", has_address), ("Face check", face)]
    return render(request, "accounts/upgrade.html", {"acc": acc, "rows": rows, "nxt": nxt, "checks": checks})


@login_required
@require_POST
def recheck(request):
    acc = refresh_tier(request.user)
    if acc:
        messages.success(request, f"You are on Tier {acc.tier}.")
    return redirect("accounts:upgrade")
