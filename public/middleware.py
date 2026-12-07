PUBLIC = {"/", "/about/", "/security/", "/contact/", "/robots.txt", "/sitemap.xml"}


class NoIndexMiddleware:
    """Everything except the public pages tells search engines not to index it, whatever the page contains."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path not in PUBLIC and not request.path.startswith("/static/"):
            response.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
        return response