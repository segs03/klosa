import json

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_safe

PAGES = {
    "about": {"path": "/about/", "title": "About Klosa | Kelohim Innovation",
              "description": "Klosa is a digital money app built in Lagos by Kelohim Innovation. Learn who we are and what we are building.",
              "heading": "About Klosa",
              "paragraphs": ["Klosa is a digital money app from Kelohim Innovation, a company registered in Nigeria (RC 7360970).",
                             "We are building a simple way to hold money, send it to other people, and save toward your goals, with strong security from the first day.",
                             "Our tagline says it best: get closer to your assets."]},
    "security": {"path": "/security/", "title": "Security at Klosa | Fingerprint login and face verification",
                 "description": "How Klosa protects your account: passkey and fingerprint login, a transaction PIN, face verification and two-person approval for staff actions.",
                 "heading": "How we keep your money safe",
                 "paragraphs": ["Sign in with a passkey or fingerprint, and protect every payment with your own transaction PIN.",
                                "A short face check confirms that the person using an account is its owner.",
                                "Staff actions that move money need two different people, and every action is recorded."]},
    "contact": {"path": "/contact/", "title": "Contact Klosa | Kelohim Innovation",
                "description": "Contact Klosa and Kelohim Innovation, Lagos, Nigeria, for support and enquiries.",
                "heading": "Contact us",
                "paragraphs": ["Kelohim Innovation, Mosobalaje Street, Kola, Lagos, Nigeria.",
                               "Phone: +234 913 268 1864. Email: kelohim.innovation@gmail.com."]},
}
CONTACT = {"contact_email": "kelohim.innovation@gmail.com", "contact_phone": "+234 913 268 1864",
           "contact_phone_href": "+2349132681864", "contact_address": "Mosobalaje Street, Kola, Lagos, Nigeria"}
HOME = {"path": "/", "title": "Klosa: send, receive and save money in Nigeria",
        "description": "Open a Klosa account to send and receive money, request payments and save toward your goals, secured by fingerprint login and face verification."}


def _base():
    url = settings.SITE_URL.strip().rstrip("/")
    # guard against a missing colon, e.g. "https//example.com"
    for scheme in ("https", "http"):
        if url.startswith(scheme + "//"):
            url = scheme + "://" + url[len(scheme) + 2:]
    return url


def _ctx(page, **extra):
    base = _base()
    ctx = {"title": page["title"], "description": page["description"], "canonical": base + page["path"],
           "site": base, "verify": getattr(settings, "GOOGLE_SITE_VERIFICATION", "")}
    ctx.update(extra)
    return ctx


def _jsonld():
    base = _base()
    data = {"@context": "https://schema.org", "@type": "Organization", "name": "Klosa", "legalName": "Kelohim Innovation",
            "url": base, "logo": base + "/static/images/klosa-192.png",
            "address": {"@type": "PostalAddress", "streetAddress": "Mosobalaje Street, Kola", "addressLocality": "Lagos", "addressCountry": "NG"},
            "contactPoint": {"@type": "ContactPoint", "email": "kelohim.innovation@gmail.com", "contactType": "customer support"}}
    return json.dumps(data).replace("</", "<\\/")          # cannot close the script tag early


def home(request):
    if request.user.is_authenticated:
        return redirect("accounts:home")
    return render(request, "public/home.html", _ctx(HOME, jsonld=_jsonld()))


def page(request, key):
    p = PAGES[key]
    # about/security/contact each have a designed template (public/<key>.html)
    return render(request, f"public/{key}.html", _ctx(p, heading=p["heading"], paragraphs=p["paragraphs"], **CONTACT))


@require_safe
def robots(request):
    lines = ["User-agent: *", "Allow: /$", "Allow: /about/", "Allow: /security/", "Allow: /contact/", "Allow: /sitemap.xml", "Allow: /static/",
             "Disallow: /", "", f"Sitemap: {_base()}/sitemap.xml"]       # the admin address is deliberately not listed
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")


@require_safe
def sitemap(request):
    urls = [HOME["path"]] + [p["path"] for p in PAGES.values()]
    body = "".join(f"<url><loc>{_base()}{u}</loc></url>" for u in urls)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'
    return HttpResponse(xml, content_type="application/xml")