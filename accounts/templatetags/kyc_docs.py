"""{% verification_documents as docs %} for the profile page: the user's address proof, ID and BVN with their status.

Built on build_journey() from hub.py, so the profile, the verification hub and the ID/BVN page always agree.
Put this file in accounts/templatetags/ (that folder needs an empty __init__.py).
"""
import logging

from django import template
from django.urls import NoReverseMatch, reverse

from accounts.hub import ACTIONABLE, build_journey
from accounts.models import Account

log = logging.getLogger("kyc.audit")
register = template.Library()

# (journey step key, title)
DOCUMENTS = (("address", "Proof of address"), ("id", "Government ID"), ("bvn", "BVN"))

HINTS = {
    "address": {"done": "Approved", "review": "A reviewer is checking it", "more": "We need more information",
                "rejected": "Not accepted. Add a new bill", "todo": "A recent utility bill with your name and address"},
    "id": {"done": "NIN, passport or licence verified", "review": "A reviewer is checking it",
           "more": "We need more information", "rejected": "Not accepted. Send it again",
           "todo": "NIN, passport or driver's licence"},
    "bvn": {"done": "Checked with the bank verification service", "review": "Being checked",
            "more": "We need more information", "rejected": "Could not be verified. Try again", "todo": "11 digits"},
}
CHIPS = {"done": ("Verified", "ok"), "review": ("In review", "warn"), "more": ("More info", "bad"),
         "rejected": ("Not accepted", "bad"), "todo": ("Add", "mute")}


def _hub_url():
    try:
        return reverse("accounts:verify_hub")
    except NoReverseMatch:
        return "#"


@register.simple_tag(takes_context=True)
def verification_documents(context):
    request = context.get("request")
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return []
    try:
        account = context.get("account") or Account.objects.get(user=user)
        steps = {s["key"]: s for s in build_journey(user, account)["steps"]}
    except Exception:                       # the profile must still open if the journey cannot be built
        log.exception("Could not build the document list for user %s", getattr(user, "pk", None))
        return []

    docs = []
    for key, title in DOCUMENTS:
        step = steps.get(key)
        if not step:
            continue
        state, locked = step["state"], step.get("locked", False)
        if locked:
            label, tone = "Locked", "mute"
            hint = "Do the face check first" if key == "id" else "Opens after Tier 2"
        else:
            label, tone = CHIPS.get(state, CHIPS["todo"])
            hint = HINTS[key].get(state, "")
        # Only send people to the step page when there is something for them to do there.
        go_to_step = state in ACTIONABLE and not locked and step.get("url")
        docs.append({"key": key, "title": title, "hint": hint, "label": label, "tone": tone,
                     "href": step["url"] if go_to_step else _hub_url()})
    return docs
