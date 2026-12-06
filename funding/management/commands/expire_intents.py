from django.core.management.base import BaseCommand

from funding.contributor import expire_stale_intents


class Command(BaseCommand):
    help = "Mark deposit notices whose time ran out as expired. Run it daily."

    def handle(self, *args, **opts):
        self.stdout.write(f"expired: {expire_stale_intents()}")
