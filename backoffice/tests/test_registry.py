from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse

from backoffice import registry
from backoffice.registry import Tile

User = get_user_model()
_n = iter(range(1, 10**6))


def staff(*codes):
    s = User.objects.create_user(f"s{next(_n)}", password="pass12345", is_staff=True)
    s.user_permissions.add(*Permission.objects.filter(codename__in=codes))
    return User.objects.get(pk=s.pk)


CARDS = Tile("Card requests", "backoffice:cards", "fa-credit-card", ("cards.approve_cardorder",))


class RegistryTests(TestCase):
    def test_a_tile_needs_its_permission(self):
        with mock.patch.object(registry, "TILES", [CARDS]):
            self.assertEqual(registry.visible_tiles(staff()), [])
            self.assertEqual(len(registry.visible_tiles(staff("approve_cardorder"))), 1)

    def test_a_missing_screen_is_skipped_not_a_crash(self):
        broken = Tile("Ghost", "nowhere:ghost", "fa-ghost", ("cards.approve_cardorder",))
        with mock.patch.object(registry, "TILES", [broken, CARDS]):
            self.assertEqual([t["title"] for t in registry.visible_tiles(staff("approve_cardorder"))], ["Card requests"])

    def test_a_failing_count_hides_the_number_but_keeps_the_tile(self):
        bad = Tile("Cards", "backoffice:cards", "fa-credit-card", ("cards.approve_cardorder",), count=lambda: 1 / 0)
        with mock.patch.object(registry, "TILES", [bad]):
            tile = registry.visible_tiles(staff("approve_cardorder"))[0]
        self.assertIsNone(tile["count"])

    def test_the_home_page_groups_the_tiles(self):
        u = staff("approve_cardorder")
        c = Client()
        c.login(username=u.username, password="pass12345")
        with mock.patch.object(registry, "TILES", [CARDS]):
            r = c.get(reverse("backoffice:home"))
        self.assertContains(r, "Operations")
        self.assertContains(r, "Card requests")

    def test_every_real_tile_has_a_screen(self):
        missing = []
        for t in registry.TILES:
            try:
                reverse(t.url)
            except Exception:
                missing.append(t.url)
        self.assertEqual(missing, [], "a tile points at a screen that does not exist yet")