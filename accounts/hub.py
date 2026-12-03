"""The verification journey and the steps page that shows it (name: accounts:verify_hub).

    1 phone   2 face check   3 one ID (NIN, passport or licence)   4 email   -> Tier 2 and the welcome gift
    5 BVN     6 address                                                      -> Tier 3

Steps 3 and 4 wait for the face check. Steps 5 and 6 wait for Tier 2.

build_journey() is the one place the six steps are worked out. It returns a dict whose keys also read as
attributes (journey.steps, step.key). This page and the ID and BVN page (kyc_views.verify_view, name
accounts:verify) both read it, so they cannot disagree. What earns
Tier 2 and Tier 3 is decided in tiers.py. Sending an ID or a BVN happens on accounts:verify.
"""
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.urls import NoReverseMatch, reverse

from face_auth.models import FaceSession

from .bonus import bonus_amount
from .kyc_services import verified_types
from .models import Account, AddressProof, KYCApplication, WelcomeBonus
from .tiers import GOV_IDS, address_ok, email_ok, face_ok

ACTIONABLE = ("todo", "more", "rejected")
APP_STATES = {"pending": "review", "under_review": "review", "additional_info": "more", "rejected": "rejected"}


class _Attr(dict):
    """A dict whose keys also read as attributes, so journey.steps and step.key work as well as journey["steps"]."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name, value):
        self[name] = value


def _app_state(done, app):
    if done:
        return "done"
    if app is None:
        return "todo"
    return APP_STATES.get(app.status, "todo")


def _url(name, **kwargs):
    try:
        return reverse(name, **kwargs)
    except NoReverseMatch:
        return ""


def _begin(purpose, again=False):
    url = _url("face_auth:begin", kwargs={"purpose": purpose}) if purpose else _url("face_auth:begin")
    url = url or _url("face_auth:begin", kwargs={"purpose": "upgrade"})
    return url + ("?again=1" if again else "")


def _face(user, account):
    if face_ok(user, account):
        return "done", ""
    last = FaceSession.objects.filter(user=user).exclude(status__in=("capturing", "expired")).first()
    if last and last.status == "review":
        return "review", ""
    if last and last.status == "failed":
        return "rejected", last.reason
    return "todo", ""


def build_journey(user, account=None, types=None, apps=None):
    account = account or Account.objects.get(user=user)
    types = verified_types(user) if types is None else types
    if apps is None:
        apps = {a.document_type: a for a in KYCApplication.objects.filter(user=user).order_by("submitted_at")}

    face_state, face_note = _face(user, account)
    gov_apps = [a for t, a in apps.items() if t in GOV_IDS]
    gov_app = max(gov_apps, key=lambda a: a.submitted_at) if gov_apps else None
    id_state = _app_state(bool(set(types) & GOV_IDS), gov_app)
    email_state = "done" if email_ok(user) else "todo"
    bvn_state = _app_state("bvn" in types, apps.get("bvn"))
    if address_ok(user):
        address_state = "done"
    else:
        proof = AddressProof.objects.filter(user=user).order_by("-pk").first()
        address_state = {"approved": "done", "pending": "review", "rejected": "rejected"}.get(
            proof.status if proof else "", "todo")

    enrolled = bool(getattr(user, "face_enrollment", None))
    steps = [_Attr(s) for s in [
        {"n": 1, "key": "phone", "title": "Phone number", "hint": "Verified when you signed up.",
         "state": "done", "url": "", "cta": ""},
        {"n": 2, "key": "face", "title": "Face check",
         "hint": face_note or "Three quick photos. It protects your money.",
         "state": face_state, "url": _begin(None if enrolled else "signup"), "cta": "Start face check"},
        {"n": 3, "key": "id", "title": "Government ID",
         "hint": "NIN, passport or driver's licence.", "state": id_state,
         "url": _url("accounts:verify"), "cta": "Add government ID" if id_state == "todo" else "Update your ID"},
        {"n": 4, "key": "email", "title": "Email address", "hint": "We send you a code to confirm it.",
         "state": email_state, "url": _url("accounts:email"), "cta": "Verify email"},
        {"n": 5, "key": "bvn", "title": "Bank verification number (BVN)",
         "hint": "11 digits. Opens after Tier 2.", "state": bvn_state,
         "url": _url("accounts:verify"), "cta": "Verify BVN" if bvn_state == "todo" else "Try BVN again"},
        {"n": 6, "key": "address", "title": "Proof of address",
         "hint": "A recent utility bill. Opens after Tier 2.", "state": address_state,
         "url": _url("accounts:address"), "cta": "Add proof of address"},
    ]]

    tier2 = account.kyc_tier >= 1
    for s in steps:
        open_step = s["state"] in ACTIONABLE
        needs_face = s["key"] in ("id", "email") and face_state != "done"
        needs_tier2 = s["key"] in ("bvn", "address") and not tier2
        s["locked"] = open_step and (needs_face or needs_tier2)
        s["current"] = False
        s["note"] = face_note if s["key"] == "face" else ""
        if s["locked"] and needs_face:
            s["hint"] = "Do the face check first. " + s["hint"]
    current = next((s for s in steps if s["state"] in ACTIONABLE and not s["locked"]), None)
    if current:
        current["current"] = True

    again = ""
    if id_state == "review" and face_state == "done":
        pending = [a for t, a in apps.items() if t in GOV_IDS and a.status in ("pending", "under_review")]
        try:
            from face_auth.service import face_matches_id
            if pending and not face_matches_id(user, since=max(a.submitted_at for a in pending)):
                again = _begin("upgrade", again=True)
        except Exception:
            again = ""

    return _Attr(
        steps=steps, current=current, total=len(steps),
        in_review=next((s for s in steps if s["state"] == "review"), None),
        done_count=sum(1 for s in steps if s["state"] == "done"),
        tier=account.tier,
        to_tier2=0 if tier2 else sum(1 for s in steps[1:4] if s["state"] != "done"),
        waiting_review=id_state == "review", again=again,
    )


@login_required
def verify_hub(request):
    account = get_object_or_404(Account, user=request.user)
    given = WelcomeBonus.objects.filter(user=request.user).first()
    return render(request, "accounts/verify_hub.html", {
        "journey": build_journey(request.user, account),
        "bonus_given": given,
        "bonus_amount": None if given else bonus_amount(),
    })
