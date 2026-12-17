import logging
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone

from transactions.models import Transaction
from .credit_services import _get_credit_policy, eligibility_problem
from .models import Account, KYCApplication, WelcomeBonus
from .tiers import face_ok

BONUS_MIN_KYC_TIER = 1      # the gift is paid when the account reaches Tier 2 (kyc_tier 1)

log = logging.getLogger(__name__)


def bonus_amount():
    if not getattr(settings, "WELCOME_BONUS_ENABLED", False):
        return None
    return Decimal(str(getattr(settings, "WELCOME_BONUS_AMOUNT", "200000")))


def bonus_fund_enabled():
    """Set WELCOME_BONUS_USE_FUND=True once the bonus fund is funded. Until then the old budget setting applies."""
    return bool(getattr(settings, "WELCOME_BONUS_USE_FUND", False))


def _lock_bonus_budget(use_fund):
    """Make the budget check one-at-a-time, so two people reaching Tier 2 together cannot both spend the last of it."""
    from funding.models import LedgerAccount
    LedgerAccount.objects.select_for_update().filter(code="2400" if use_fund else "5200").first()


def credit_offer(account):
    """(eligible, text) for the credit notice."""
    min_age = int(getattr(settings, "CREDIT_MIN_ACCOUNT_AGE_DAYS", 30))
    left = min_age - (timezone.now() - account.created_at).days
    try:
        upto = f" up to ₦{_get_credit_policy(account).maximum_limit:,.0f}"
    except ValidationError:
        upto = ""
    problem = eligibility_problem(account)
    if problem is None:
        return True, f"You can now request credit{upto}. It only takes a minute."
    if left > 0:
        return False, f"You will be able to request credit{upto} in {left} day(s)."
    return False, problem


def send_credit_offer(user, account, key="credit_offer_ready"):
    from notices.services import notify_user
    eligible, text = credit_offer(account)
    return notify_user(user, "You qualify for credit" if eligible else "Credit is coming soon", text,
                       "success" if eligible else "info",
                       reverse("accounts:credit_request") if eligible else reverse("accounts:credit"),
                       key=key if eligible else "credit_offer")

def _face_ok(user):
    acc = Account.objects.filter(user=user).first()
    if acc is None or not face_ok(user, acc):
        return False
    from face_auth.service import face_is_unique
    return face_is_unique(user)

def _id_already_paid(user):
    """True when an ID this person submitted already collected the gift on another account, such as a closed one.
    Closing an account frees its IDs so the person can register again, but the KYC applications stay on record."""
    digests = [d for d in KYCApplication.objects.filter(user=user).values_list("identity_digest", flat=True) if d]
    return bool(digests) and WelcomeBonus.objects.filter(
        user__kyc_applications__identity_digest__in=digests).exclude(user=user).exists()


def grant_welcome_bonus(user):
    """Pays once, when the account has reached Tier 2 (face check, one ID and a verified email),
    and only while the budget lasts. refresh_tier calls this after it raises the tier."""
    amount = bonus_amount()
    if amount is None or amount <= 0:
        return None
    if getattr(settings, "WELCOME_BONUS_NEEDS_FACE", True) and not _face_ok(user):
        return None
    if _id_already_paid(user):
        log.info("Welcome bonus refused for user %s: this ID already collected it on another account.", user.pk)
        return None
    use_fund = bonus_fund_enabled()
    try:
        with transaction.atomic():
            acc = Account.objects.select_for_update().filter(user=user).first()
            if (acc is None or acc.closed_at or acc.kyc_tier < BONUS_MIN_KYC_TIER
                    or WelcomeBonus.objects.filter(user=user).exists()):
                return None
            _lock_bonus_budget(use_fund)
            if use_fund:
                from funding.bonus_fund import fund_balance
                if amount > fund_balance():
                    log.warning("The welcome bonus fund is empty. User %s was not paid.", user.pk)
                    return None
            else:
                budget = Decimal(str(getattr(settings, "WELCOME_BONUS_BUDGET", "0")))
                given = WelcomeBonus.objects.aggregate(t=Sum("amount"))["t"] or Decimal("0")
                if given + amount > budget:
                    log.warning("Welcome bonus budget is used up. User %s was not paid.", user.pk)
                    return None
            ref = "WB" + uuid.uuid4().hex[:10].upper()
            bonus = WelcomeBonus.objects.create(user=user, amount=amount, reference=ref, paid_from_fund=use_fund)
            acc.balance += amount
            acc.save(update_fields=["balance"])
            Transaction.objects.create(account=acc, transaction_type="deposit", amount=amount,
                                       reference=ref, description="Welcome bonus")
            send_credit_offer(user, acc)
            return bonus
    except IntegrityError:
        return None
