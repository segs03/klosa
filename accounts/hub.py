from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.urls import NoReverseMatch, reverse

from face_auth.models import FaceSession
from .bonus import bonus_amount
from .kyc_services import verified_types
from .models import Account, AddressProof, KYCApplication, WelcomeBonus
from .tiers import bvn_required

GOV = {"nin", "passport", "drivers_license"}
LABELS = {"done": "Done", "review": "In review", "todo": "To do", "retry": "Try again", "locked": "Locked"}
RING = 213.6


def _url(names, fallback="#", **kw):
    for n in ([names] if isinstance(names, str) else names):
        try:
            return reverse(n, **kw)
        except NoReverseMatch:
            continue
    return fallback


def _begin(purpose, again=False):
    url = _url("face_auth:begin", kwargs={"purpose": purpose}) if purpose else ""
    if url in ("", "#"):
        url = _url("face_auth:begin")
    return url + ("?again=1" if again else "")


def build(user, acc):
    types = set(verified_types(user))
    apps = {a.document_type: a for a in KYCApplication.objects.filter(user=user).order_by("submitted_at")}
    waiting = {t for t, a in apps.items() if a.status in ("pending", "under_review") and t not in types}
    retry = {t for t, a in apps.items() if a.status in ("additional_info", "rejected") and t not in types}
    have, wait = len(types & GOV), len(waiting & GOV)

    sessions = FaceSession.objects.filter(user=user)
    last = sessions.exclude(status__in=("capturing", "expired")).first()
    if acc.face_verified_at or sessions.filter(status="passed").exists():
        face, note = "done", ""
    elif last and last.status == "review":
        face, note = "review", ""
    elif last and last.status == "failed":
        face, note = "retry", last.reason
    else:
        face, note = "todo", ""
    enrolled = bool(getattr(user, "face_enrollment", None))

    steps = [{"title": "Phone number", "desc": "Verified when you signed up", "state": "done", "url": "", "cta": ""},
             {"title": "Face check", "desc": "Three quick photos. It protects your money.", "state": face, "note": note,
              "url": _begin(None if enrolled else "signup"), "cta": "Start face check", "face": True}]
    idurl = _url("accounts:verify")

    def idstate(done, waiting_n, retry_hit):
        return "done" if done else "review" if waiting_n else "retry" if retry_hit else "todo"

    if bvn_required():
        steps.append({"title": "Bank verification number (BVN)", "desc": "11 digits", "cta": "Add BVN", "url": idurl,
                      "state": idstate("bvn" in types, "bvn" in waiting, "bvn" in retry)})
        steps.append({"title": "One more ID", "desc": "NIN, passport or driver's licence", "cta": "Add an ID", "url": idurl,
                      "state": idstate(have >= 1, wait >= 1, bool(retry & GOV))})
    else:
        steps.append({"title": "Government ID", "desc": "NIN, passport or driver's licence", "cta": "Add your ID", "url": idurl,
                      "state": idstate(have >= 1, wait >= 1, bool(retry & GOV))})
        steps.append({"title": "A second ID", "desc": "A different one, for the highest limits", "cta": "Add a second ID", "url": idurl,
                      "state": idstate(have >= 2, have + wait >= 2, False)})
    if getattr(settings, "KYC_EMAIL_REQUIRED", True):
        steps.append({"title": "Email address", "desc": "We send you a code", "cta": "Verify email",
                      "url": _url(["accounts:email_verify", "accounts:verify_email", "accounts:email"]),
                      "state": "done" if getattr(user, "email_verified", False) else "todo"})
    if getattr(settings, "KYC_ADDRESS_REQUIRED", True):
        ap = AddressProof.objects.filter(user=user).order_by("-pk").first()
        st = "todo" if ap is None else "done" if ap.status == "approved" else "retry" if ap.status == "rejected" else "review"
        steps.append({"title": "Proof of address", "desc": "A recent utility bill", "cta": "Add proof of address", "state": st,
                      "url": _url(["accounts:address", "accounts:address_proof", "accounts:address_submit"], "/accounts/address/")})

    for s in steps:
        s["locked"] = s["state"] in ("todo", "retry") and not s.get("face") and face != "done"
        s["label"] = LABELS["locked"] if s["locked"] else LABELS[s["state"]]
    nxt = next((s for s in steps if s["state"] in ("todo", "retry") and not s["locked"]), None)
    done = sum(s["state"] == "done" for s in steps)

    again = None
    pending = [apps[t] for t in waiting & GOV]
    if pending and face == "done":
        try:
            from face_auth.service import face_matches_id
            if not face_matches_id(user, since=max(a.submitted_at for a in pending)):
                again = _begin("upgrade", again=True)
        except Exception:
            again = None
    return steps, nxt, done, again


@login_required
def verify_hub(request):
    acc = get_object_or_404(Account, user=request.user)
    steps, nxt, done, again = build(request.user, acc)
    pct = int(done / len(steps) * 100)
    given = WelcomeBonus.objects.filter(user=request.user).exists()
    return render(request, "accounts/verify_hub.html", {
        "acc": acc, "steps": steps, "next": nxt, "done": done, "total": len(steps), "pct": pct,
        "ring": round(RING * (1 - pct / 100), 1), "again": again,
        "bonus": None if given else bonus_amount()})