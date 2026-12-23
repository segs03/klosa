import os
import secrets
import logging

from django.core.cache import cache
from django.utils.module_loading import import_string

from datetime import timedelta
from decimal import Decimal

from django.conf import settings

from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Account, BackupCode, CreditAccount, OneTimeCode

from .utils import digest, new_code, same
from beneficiary.models import Beneficiary

from transfers.models import MoneyRequest
from django.db.models import Q, Sum

from savings.models import SavingsPlan

from cashier.models import Withdrawal
from treasury.models import CashOut



log = logging.getLogger(__name__)
MAX_CODE_TRIES = 5

# Placeholder limits. Check your regulator's current KYC rules before going live.
TIER_LIMITS = {
    0: {"single": Decimal("50000"),  "daily": Decimal("100000")},
    1: {"single": Decimal("100000"), "daily": Decimal("300000")},
    2: {"single": Decimal("300000"), "daily": Decimal("1500000")},
}


def limits_for(account):
    return TIER_LIMITS.get(account.kyc_tier, TIER_LIMITS[0])


# ---------------------------------------------------------- bank account
def generate_account_number():
    for _ in range(20):
        number = str(secrets.randbelow(9 * 10**9) + 10**9)      # 10 digits, no leading zero
        if not Account.objects.filter(account_number=number).exists():
            return number
    raise RuntimeError("Could not generate an account number.")


def create_customer_account(user):
    for _ in range(5):
        try:
            with transaction.atomic():
                return Account.objects.create(
                    user=user, account_number=generate_account_number())
        except IntegrityError:          # two signups picked the same number
            continue
    raise RuntimeError("Could not create the account.")


# ----------------------------------------------------------- messages
def _sms_setting(name, default=""):
    """A setting, or the environment variable of the same name. Both are off unless you turn them on."""
    value = getattr(settings, name, None)
    return os.environ.get(name, default) if value is None else value


def _test_numbers():
    raw = _sms_setting("SMS_TEST_NUMBERS", "")
    items = raw.split(",") if isinstance(raw, str) else raw
    return {str(n).strip().replace(" ", "") for n in items if str(n).strip()}


def _sms_fallback_on():
    return str(_sms_setting("SMS_LOG_FALLBACK", "")).strip().lower() in ("1", "true", "yes", "on")


def _log_sms(phone, text, why):
    # print() goes straight to stdout, so it shows in the Render log whatever the logging setup is.
    print(f"[SMS NOT SENT: {why}] to {phone}: {text}", flush=True)
    log.warning("SMS to %s was written to the log instead of being sent (%s).", phone, why)


def _sms_backends():
    """SMS_BACKEND is one dotted path, or several separated by commas, tried in order:
    "accounts.sms_kudi.send,accounts.sms_termii.send" sends with Kudi and, if that fails, with Termii."""
    raw = getattr(settings, "SMS_BACKEND", "console")
    return [b.strip() for b in str(raw).split(",") if b.strip()] or ["console"]


def deliver_sms(phone, text):
    """TESTING AID: with SMS_TEST_NUMBERS or SMS_LOG_FALLBACK set (environment variables), the message,
    including the code, is written to the server log. Never leave either set once real customers use the app."""
    backends = _sms_backends()
    if backends == ["console"]:
        print(f"[SMS to {phone}] {text}")
        if settings.DEBUG:
            cache.set(f"devsms:{phone}", text, 900)        # so the verify page can show it
        return
    if str(phone).strip().replace(" ", "") in _test_numbers():
        _log_sms(phone, text, "test number")               # never sent to the provider
        return
    last = None
    for path in backends:
        if path == "console":
            continue
        try:
            import_string(path)(phone, text)               # a provider's send function
            return                                         # the first one that works wins
        except Exception as error:
            last = error
            log.warning("SMS backend %s failed for number ending %s: %s", path, str(phone)[-4:], error.__class__.__name__)
    if last is None:
        return
    if not _sms_fallback_on():
        raise last
    _log_sms(phone, text, f"all providers failed: {last.__class__.__name__}")


def notify(user, text):
    if user.phone_number:
        try:
            deliver_sms(user.phone_number, text)
        except Exception:
            log.exception("SMS to user %s failed", user.pk)    # the customer can ask for a new code
    if user.email:
        send_mail("Klosa Bank", text, None, [user.email], fail_silently=True)

# ----------------------------------------------------- one-time codes
def send_code(user, purpose, minutes=15):
    OneTimeCode.objects.filter(user=user, purpose=purpose, used=False).update(used=True)
    code = new_code()
    OneTimeCode.objects.create(
        user=user, purpose=purpose, code_hash=digest(purpose, user.pk, code),
        expires_at=timezone.now() + timedelta(minutes=minutes))
    notify(user, f"Klosa: your verification code is {code}. It expires in {minutes} minutes. Do not share it with anyone.")


def check_code(user, purpose, code):
    otc = (OneTimeCode.objects
           .filter(user=user, purpose=purpose, used=False, expires_at__gt=timezone.now())
           .order_by("-created_at").first())
    if not otc or otc.attempts >= MAX_CODE_TRIES:
        return False
    if same(otc.code_hash, digest(purpose, user.pk, (code or "").strip())):
        otc.used = True
        otc.save(update_fields=["used"])
        return True
    otc.attempts += 1
    otc.save(update_fields=["attempts"])
    return False


# -------------------------------------------------------- backup codes
def make_backup_codes(user, count=8):
    BackupCode.objects.filter(user=user).delete()
    codes = []
    for _ in range(count):
        c = secrets.token_hex(5)
        BackupCode.objects.create(user=user, code_hash=digest("backup", user.pk, c))
        codes.append(f"{c[:5]}-{c[5:]}")
    return codes


def use_backup_code(user, raw):
    c = (raw or "").replace("-", "").replace(" ", "").lower()
    bc = BackupCode.objects.filter(
        user=user, used_at__isnull=True, code_hash=digest("backup", user.pk, c)).first()
    if not bc:
        return False
    bc.used_at = timezone.now()
    bc.save(update_fields=["used_at"])
    return True



        
class CloseBlocked(Exception):
    pass


def closure_blockers(account):
    reasons = []
    if account.balance > 0:
        reasons.append(f"Move your remaining ₦{account.balance:,.2f} out of your account first.")
    credit = CreditAccount.objects.filter(account=account).first()
    if credit and credit.outstanding_balance > 0:
        reasons.append(f"Repay your credit balance of ₦{credit.outstanding_balance:,.2f} first.")
    
    
    saved = SavingsPlan.objects.filter(account=account, status="active").aggregate(t=Sum("balance"))["t"]
    
    if saved:
        reasons.append(f"Withdraw your savings of ₦{saved:,.2f} first.")
        
        
    if Withdrawal.objects.filter(account=account, status="processing").exists():
        reasons.append("Wait for your pending withdrawal to finish first.")
    
    if CashOut.objects.filter(account=account, status="held").exists():
        reasons.append("Collect or wait for your pending cash withdrawal first.")

    return reasons



def cancel_with_provider(card):
    """Call your card issuer's cancel endpoint using card.provider_card_id.
    Return True only when the issuer confirms."""
    return False        # replace when you connect an issuer


def close_customer_account(user, account):
    from cards.models import BankCard      # imported here to avoid a circular import
    from .models import VerifiedDocument, VerifiedIdentity
    
    with transaction.atomic():
        acc = Account.objects.select_for_update().get(pk=account.pk)    # lock, then re-check
        blockers = closure_blockers(acc)
        
        SavingsPlan.objects.filter(account=acc, status="active", balance=0).update(
            status="closed", closed_at=timezone.now())
        
        if blockers:
            raise CloseBlocked(blockers[0])

        card_ids = list(BankCard.objects.select_for_update()
                        .filter(account=acc).exclude(status="cancelled")
                        .values_list("pk", flat=True))
        BankCard.objects.filter(pk__in=card_ids).update(
            status="cancelled", online_enabled=False, updated_at=timezone.now())

        CreditAccount.objects.filter(account=acc).update(status="closed")
        user.passkeys.all().delete()
        BackupCode.objects.filter(user=user).delete()
        OneTimeCode.objects.filter(user=user).delete()
        
        Beneficiary.objects.filter(owner=user).update(is_active=False)
        
        MoneyRequest.objects.filter(Q(requester=user) | Q(recipient=user), status="pending").update(status="cancelled")
        
            # Let the same person register again: free their verified IDs. The KYC applications stay on record,
    # and the welcome gift guard in bonus.py uses them to stop a second gift.
        VerifiedDocument.objects.filter(user=user).delete()
        VerifiedIdentity.objects.filter(user=user).delete()
        
        # Let the same person register again: free their verified IDs. The KYC applications stay on record,
        # and the welcome gift guard in bonus.py uses them to stop a second gift.
        from .models import VerifiedDocument, VerifiedIdentity
        VerifiedDocument.objects.filter(user=user).delete()
        VerifiedIdentity.objects.filter(user=user).delete()

        acc.closed_at = timezone.now()
        acc.save(update_fields=["closed_at"])

        user.is_active = False
        user.phone_number = None
        user.email = None
        user.username = f"closed{user.pk}"
        user.set_unusable_password()
        user.save()

    # after the commit: tell the issuer. A failure here never undoes the closure.
    for card in BankCard.objects.filter(pk__in=card_ids):
        try:
            if cancel_with_provider(card):
                BankCard.objects.filter(pk=card.pk).update(provider_token="")
            else:
                log.warning("Card %s is cancelled here but not yet at the issuer", card.pk)
        except Exception:
            log.exception("Issuer cancel failed for card %s", card.pk)