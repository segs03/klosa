from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Account, VerifiedDocument, VerifiedIdentity
from accounts.utils import normalize_phone

User = get_user_model()


class Command(BaseCommand):
    help = ("Free the phone, email and verified IDs of a CLOSED account so the person can register again. "
            "Accounts closed from the app are released automatically; this is for ones closed before that, "
            "or closed another way. It refuses open accounts and staff accounts.")

    def add_arguments(self, parser):
        parser.add_argument("who", help="the user id, the username, or the phone number the account still holds")

    def find(self, who):
        if who.isdigit() and len(who) < 9:                      # a user id. Phone numbers are 11 digits.
            return User.objects.filter(pk=int(who)).first()
        user = User.objects.filter(username=who).first()
        if user:
            return user
        number = normalize_phone(who)
        return User.objects.filter(phone_number=number).first() if number else None

    def handle(self, *args, who, **opts):
        user = self.find(who)
        if user is None:
            raise CommandError("No account found. Closed accounts no longer hold their phone, so use the user id.")
        acc = Account.objects.filter(user=user).first()
        if acc is None or not acc.closed_at:
            raise CommandError("Only a closed account can be released.")
        if user.is_staff:
            raise CommandError("Staff accounts are not released here.")
        with transaction.atomic():
            # update() skips save(), so email_normalized must be cleared here too
            User.objects.filter(pk=user.pk).update(phone_number=None, phone_verified=False, email=None,
                                                   email_normalized=None, email_verified=False, is_active=False)
            VerifiedDocument.objects.filter(user=user).delete()
            VerifiedIdentity.objects.filter(user=user).delete()
        self.stdout.write(f"Released user {user.pk}. Their KYC applications and face template are kept on record.")
