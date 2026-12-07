from django.contrib.sitemaps import Sitemap
from django.urls import reverse

class PublicSitemap(Sitemap):
    changefreq = "monthly"
    priority = 0.8
    protocol = "https"

    def items(self):
        return ["public:home", "public:about", "public:contact"]  # adjust to your names

    def location(self, item):
        return reverse(item)