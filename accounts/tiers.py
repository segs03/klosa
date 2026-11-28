from django.conf import settings
from django.db import transaction

from .kyc_services import verified_types
from .models import Account, AddressProof

# Any one verified ID (BVN, NIN, passport or driver's licence) plus a verified email opens Tier 2.
# Tier 3 adds a second, different ID, an approved address and the face check.
# While KYC_BVN_REQUIRED is on, the old rule applies: BVN is compulsory, plus one more ID for Tier 3.
REQUIRED_ID = "bvn"                  # kept for older imports; only compulsory while KYC_BVN_REQUIRED is on
ALL_IDS = {"bvn", "nin", "passport", "drivers_license"}
SECOND_IDS = {"nin", "passport", "drivers_license"}


def bvn_required():
    return bool(getattr(settings, "KYC_BVN_REQUIRED", False))


def tier_text():
    if bvn_required():
        return [
            (1, "Phone verified", "Send, receive, save and pay"),
            (2, "BVN verified and email verified",
             "Higher limits, cash withdrawals, betting, physical and credit cards"),
            (3, "BVN, one more ID, your address and a face check", "The highest limits"),
        ]
    return [
        (1, "Phone verified", "Send, receive, save and pay"),
        (2, "One ID (BVN, NIN, passport or licence) and a verified email",
         "Higher limits, cash withdrawals, betting, physical and credit cards"),
        (3, "A second ID, your address and a face check", "The highest limits"),
    ]


TIERS = tier_text()      # for code that imports it; pages that must follow the setting call tier_text()


def has_primary_id(types):
    """The ID that opens Tier 2."""
    if bvn_required():
        return "bvn" in types
    return bool(set(types) & ALL_IDS)


def has_required_ids(types):
    """The IDs Tier 3 needs."""
    if bvn_required():
        return "bvn" in types and bool(set(types) & SECOND_IDS)
    return len(set(types) & ALL_IDS) >= 2


def address_ok(user):
    if not getattr(settings, "KYC_ADDRESS_REQUIRED", True):
        return True
    return AddressProof.objects.filter(user=user, status="approved").exists()


def email_ok(user):
    if not getattr(settings, "KYC_EMAIL_REQUIRED", True):
        return True
    return bool(user.email_verified_at)


def earned(user, account):
    types = verified_types(user)
    if not has_primary_id(types) or not email_ok(user):
        return 0                                           # no first ID or no email, no upgrade
    if has_required_ids(types) and account.face_verified_at and address_ok(user):
        return 2
    return 1


def refresh_tier(user):
    """Raises a tier when the customer qualifies. It never lowers one: that is a compliance decision."""
    with transaction.atomic():
        acc = Account.objects.select_for_update().filter(user=user).first()
        if acc is None or acc.closed_at:
            return None
        new = earned(user, acc)
        if new > acc.kyc_tier:
            acc.kyc_tier = new
            acc.save(update_fields=["kyc_tier"])       # update_fields lets the notice signal see the change
        from .bonus import grant_welcome_bonus
        grant_welcome_bonus(user)          # pays only if every rule is met, and only once
        return acc
