"""Everything a search engine may see, in one place.

Add a page to PAGES and it becomes public everywhere at once: its route, the sitemap, robots.txt and the
exemption from the no-index header. Before this, the same list was typed three times and a page missing
from one copy would have been hidden from Google without anyone noticing.
"""
BRAND = "eKlosa"                      # what the domain says and what people search for
ALT_NAMES = ["Klosa"]                 # what the app says; helps Google connect the two
LEGAL_NAME = "Kelohim Innovation"
RC_NUMBER = "7360970"
TAGLINE = "Get closer to your assets"
ABOUT = (f"{BRAND} (also written Klosa) is a digital money app from {LEGAL_NAME}, Lagos, Nigeria. "
         "Open an account with your phone number, send and receive money, and save toward your goals.")

CONTACT = {"contact_email": "kelohim.innovation@gmail.com", "contact_phone": "+234 913 268 1864",
           "contact_phone_href": "+2349132681864", "contact_address": "Mosobalaje Street, Kola, Lagos, Nigeria"}

HOME = {"path": "/", "title": "eKlosa: send, receive and save money in Nigeria",
        "description": "Open a free eKlosa (Klosa) account with your phone number. Send and receive money, request payments "
                       "and save toward your goals, secured by fingerprint login."}

PAGES = {
    "about": {"path": "/about/", "title": "About eKlosa | Kelohim Innovation",
              "description": "eKlosa, also written Klosa, is a digital money app built in Lagos by Kelohim Innovation. "
                             "Learn who we are and what we are building.",
              "heading": "About eKlosa",
              "paragraphs": [f"eKlosa, also written Klosa, is a digital money app from {LEGAL_NAME}, a company registered in Nigeria (RC {RC_NUMBER}).",
                             "We are building a simple way to hold money, send it to other people, and save toward your goals, with strong security from the first day.",
                             "Our tagline says it best: get closer to your assets."]},
    "security": {"path": "/security/", "title": "Security at eKlosa | Fingerprint login and face verification",
                 "description": "How eKlosa protects your account: passkey and fingerprint login, a transaction PIN, face "
                                "verification and two-person approval for staff actions.",
                 "heading": "How we keep your money safe",
                 "paragraphs": ["Sign in with a passkey or fingerprint, and protect every payment with your own transaction PIN.",
                                "A short face check confirms that the person using an account is its owner.",
                                "Staff actions that move money need two different people, and every action is recorded."]},
    "contact": {"path": "/contact/", "title": "Contact eKlosa | Kelohim Innovation",
                "description": "Contact eKlosa and Kelohim Innovation, Lagos, Nigeria, for support and enquiries.",
                "heading": "Contact us",
                "paragraphs": [f"{LEGAL_NAME}, {CONTACT['contact_address']}.",
                               f"Phone: {CONTACT['contact_phone']}. Email: {CONTACT['contact_email']}."]},
}

SPECIAL = {"/robots.txt", "/sitemap.xml", "/favicon.ico"}      # served to crawlers, never "pages"


def public_paths():
    return {HOME["path"], *(p["path"] for p in PAGES.values())} | SPECIAL


def all_pages():
    """Home first, then the rest, for the sitemap."""
    return [HOME] + list(PAGES.values())
