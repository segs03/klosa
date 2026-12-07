import re

from django.apps import apps
from django.core.management.base import BaseCommand
from django.urls import NoReverseMatch, URLPattern, URLResolver, get_resolver, reverse

from backoffice.registry import TILES

LOOKS_STAFF = re.compile(r"staff|queue|review|intents|contributions|periods|settle|approve|assess|pay/|cash")


def walk(patterns, prefix="", ns=""):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from walk(p.url_patterns, prefix + str(p.pattern), ns + (p.namespace + ":" if p.namespace else ""))
        elif isinstance(p, URLPattern):
            yield ns + (p.name or ""), prefix + str(p.pattern)


class Command(BaseCommand):
    help = "Show staff screens and permissions that no console tile covers"

    def handle(self, *args, **opts):
        listed = {t.url for t in TILES}
        used = {p for t in TILES for p in t.perms}

        self.stdout.write("\n1. Tiles whose screen does not exist (fix the url name):")
        for t in TILES:
            try:
                reverse(t.url)
            except NoReverseMatch:
                self.stdout.write(f"   {t.title}: {t.url}")

        self.stdout.write("\n2. Screens that look like staff pages but have no tile:")
        for name, route in sorted(set(walk(get_resolver().url_patterns))):
            if name and name not in listed and "<" not in route and LOOKS_STAFF.search(route + name):
                self.stdout.write(f"   {name:40} /{route}")

        self.stdout.write("\n3. Custom permissions that no tile uses (a role needs a screen for them):")
        for model in apps.get_models():
            for codename, _ in model._meta.permissions:
                label = f"{model._meta.app_label}.{codename}"
                if label not in used:
                    self.stdout.write(f"   {label}")
        self.stdout.write("")