"""Builders for what search engines read: canonical addresses, structured data, robots.txt and the sitemap."""
import json

from django.conf import settings

from . import pages


def base_url():
    url = settings.SITE_URL.strip().rstrip("/")
    for scheme in ("https", "http"):                         # guard against a missing colon, e.g. "https//example.com"
        if url.startswith(scheme + "//"):
            url = scheme + "://" + url[len(scheme) + 2:]
    return url


def page_context(page, **extra):
    base = base_url()
    ctx = {"title": page["title"], "description": page["description"], "canonical": base + page["path"],
           "site": base, "site_name": pages.BRAND, "og_image": base + "/static/images/klosa-512.png",
           "verify": getattr(settings, "GOOGLE_SITE_VERIFICATION", "")}
    ctx.update(extra)
    return ctx


def jsonld():
    """One script with two linked things: the organisation, and the website with both of its names.
    The website name is what Google can show above the result instead of the bare domain."""
    base = base_url()
    org = {"@type": "Organization", "@id": base + "/#organization", "name": pages.BRAND, "alternateName": pages.ALT_NAMES,
           "legalName": pages.LEGAL_NAME, "url": base, "description": pages.ABOUT, "slogan": pages.TAGLINE,
           "areaServed": {"@type": "Country", "name": "Nigeria"},
           "logo": {"@type": "ImageObject", "url": base + "/static/images/klosa-192.png"},
           "identifier": {"@type": "PropertyValue", "propertyID": "CAC RC number", "value": pages.RC_NUMBER},
           "address": {"@type": "PostalAddress", "streetAddress": "Mosobalaje Street, Kola", "addressLocality": "Lagos",
                       "addressCountry": "NG"},
           "contactPoint": {"@type": "ContactPoint", "email": pages.CONTACT["contact_email"],
                            "telephone": pages.CONTACT["contact_phone_href"], "contactType": "customer support"}}
    social = [u for u in getattr(settings, "SOCIAL_LINKS", []) if u]
    if social:
        org["sameAs"] = social                                # add LinkedIn, X, Instagram in settings when they exist
    site = {"@type": "WebSite", "@id": base + "/#website", "url": base, "name": pages.BRAND,
            "alternateName": pages.ALT_NAMES, "inLanguage": "en-NG", "description": pages.ABOUT,
            "publisher": {"@id": base + "/#organization"}}
    return json.dumps({"@context": "https://schema.org", "@graph": [org, site]}).replace("</", "<\\/")   # cannot close the script tag early


def robots_txt():
    """Crawlers may read everything. Private pages stay out of Google because every one of them carries a
    no-index header, which Google can only see if it is allowed to fetch the page. Blocking them here would
    hide that header and could leave an old listing stuck in the results."""
    return "\n".join(["User-agent: *", "Allow: /", "", f"Sitemap: {base_url()}/sitemap.xml"]) + "\n"


def sitemap_xml():
    base = base_url()
    body = "".join(f"<url><loc>{base}{p['path']}</loc></url>" for p in pages.all_pages())
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>')
