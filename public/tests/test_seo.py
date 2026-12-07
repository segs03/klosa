import json
import re

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import Account

User = get_user_model()


class SeoTests(TestCase):
    def test_the_home_page_has_a_title_description_canonical_and_valid_structured_data(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertEqual(len(re.findall(r"<h1[ >]", html)), 1)
        self.assertRegex(html, r'<meta name="description" content="[^"]{40,160}"')
        self.assertRegex(html, r'<link rel="canonical" href="http[^"]+/"')
        data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
        self.assertEqual(data["@type"], "Organization")

    def test_public_pages_can_be_indexed_and_private_ones_cannot(self):
        for url in ("/", "/about/", "/security/", "/contact/"):
            self.assertNotIn("X-Robots-Tag", self.client.get(url))
        for url in ("/accounts/login/", "/accounts/signup/", "/staff/"):
            self.assertIn("noindex", self.client.get(url)["X-Robots-Tag"])

    def test_robots_blocks_everything_but_the_public_pages(self):
        body = self.client.get("/robots.txt").content.decode()
        self.assertIn("Disallow: /\n", body)
        self.assertIn("Allow: /about/", body)
        self.assertIn("Sitemap:", body)
        self.assertNotIn("/staff/", body)                          # private paths are not advertised

    def test_the_sitemap_lists_only_public_pages(self):
        r = self.client.get("/sitemap.xml")
        self.assertEqual(r["Content-Type"], "application/xml")
        body = r.content.decode()
        self.assertIn("/about/", body)
        self.assertNotIn("/accounts/", body)

    def test_a_signed_in_visitor_is_sent_to_the_app(self):
        u = User.objects.create_user("ann", password="pass12345")
        Account.objects.create(user=u, account_number="1000000001")
        c = Client()
        c.login(username="ann", password="pass12345")
        self.assertRedirects(c.get("/"), reverse("accounts:home"), fetch_redirect_response=False)