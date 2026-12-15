from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponsePermanentRedirect

from . import pages, seo


class NoIndexMiddleware:
    """Everything except the public pages tells search engines not to index it, whatever the page contains."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path not in pages.public_paths() and not request.path.startswith("/static/"):
            response.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
        return response


class CanonicalHostMiddleware:
    """One address for the whole site. A visit to www, or to the old onrender.com address, is sent to SITE_URL with a
    permanent redirect, so Google sees one site instead of copies of it.

    Only GET and HEAD are redirected: a payment provider that still posts a webhook to an old address must not be
    bounced. /healthz/ is never redirected, so Render's health check always gets a plain answer. Off while SITE_URL is
    the local default."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        parts = urlsplit(seo.base_url())
        local = parts.hostname in ("localhost", "127.0.0.1", "") or settings.DEBUG
        if (not local and request.method in ("GET", "HEAD") and request.path != "/healthz/"
                and request.get_host().lower() != parts.netloc.lower()):
            return HttpResponsePermanentRedirect(f"{parts.scheme}://{parts.netloc}{request.get_full_path()}")
        return self.get_response(request)
