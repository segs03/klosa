from django.conf import settings
from django.db import transaction

from .kyc_services import verified_types
from .models import Account, AddressProof

# The six steps, in the order the customer does them:
#   1 phone, 2 face check, 3 one ID (NIN, passport or licence), 4 email   -> Tier 2 and the welcome gift
#   5 BVN, 6 address                                                      -> Tier 3
# The numbers below are kyc_tier values: 0 is Tier 1, 1 is Tier 2, 2 is Tier 3.
GOV_IDS = {"nin", "passport", "drivers_license"}
ALL_IDS = GOV_IDS | {"bvn"}
SECOND_IDS = GOV_IDS                 # kept for older imports
REQUIRED_ID = "bvn"                  # kept for older imports; BVN is now the Tier 3 step


def bvn_required():
    return False                     # kept so older imports still work; BVN is no longer a switch


def tier_text():
    return [
        (1, "Phone verified", "Send, receive, save and pay"),
        (2, "A face check, one ID (NIN, passport or licence) and a verified email",
         "Your welcome gift, higher limits, cash withdrawals, betting, physical and credit cards"),
        (3, "Your BVN and your address", "The highest limits"),
    ]


TIERS = tier_text()      # for code that imports it


def has_primary_id(types):
    """The ID that opens Tier 2: a NIN, passport or driver's licence. BVN is kept for Tier 3."""
    return bool(set(types) & GOV_IDS)


def has_required_ids(types):
    """The IDs Tier 3 needs: the Tier 2 ID plus the BVN."""
    return has_primary_id(types) and "bvn" in types


def face_ok(user, account):
    if not getattr(settings, "KYC_FACE_REQUIRED", True):
        return True
    if account.face_verified_at:
        return True
    from face_auth.models import FaceSession          # imported here to avoid a circular import
    return FaceSession.objects.filter(user=user, status="passed").exists()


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
    if not (face_ok(user, account) and has_primary_id(types) and email_ok(user)):
        return 0                                           # Tier 2 needs the face check, one ID and the email
    if "bvn" in types and address_ok(user):
        return 2                                           # Tier 3 adds the BVN and the address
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
        grant_welcome_bonus(user)          # pays only once the account is on Tier 2, and only once
        return acc
