
"""
Django settings for Klosa Bank.
"""

import os
import sys
import dj_database_url
from pathlib import Path


from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured
from decimal import Decimal


# ============================================================
# 1. PROJECT PATHS AND ENVIRONMENT
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

DJANGO_ENV = os.environ.get(
    "DJANGO_ENV", "development"
).strip().lower()

TESTING = "test" in sys.argv

if DJANGO_ENV == "production":
    load_dotenv("/etc/klosa/env", override=False)
else:
    load_dotenv(BASE_DIR / ".env", override=False)


def env(name, default=""):
    return os.environ.get(name, default)


def flag(name, default=False):
    return env(
        name, "1" if default else "0"
    ).strip().lower() in ("1", "true", "yes", "on")


# ============================================================
# 2. CORE SECURITY SETTINGS
# ============================================================

DEBUG = flag("DJANGO_DEBUG", False)

SECRET_KEY = env("SECRET_KEY")

if not SECRET_KEY:
    if DEBUG or TESTING:
        SECRET_KEY = "dev-only-not-a-secret-" + "x" * 40
    else:
        raise ImproperlyConfigured("SECRET_KEY is not set.")

ALLOWED_HOSTS = [
    host.strip()
    for host in env("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in env("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

ADMIN_URL = env("ADMIN_URL", "admin/")

SITE_URL = env("SITE_URL", "http://localhost:8000")


# ============================================================
# 3. APPLICATION SWITCHES
# ============================================================

FEATURES = {
    "bills": flag("FEATURE_BILLS", DEBUG or TESTING),
    "cashier": flag("FEATURE_CASHIER", DEBUG or TESTING),
    "cards": flag("FEATURE_CARDS", DEBUG or TESTING),
    "credit": flag("FEATURE_CREDIT", DEBUG or TESTING),
}

STAFF_2FA_REQUIRED = flag(
    "STAFF_2FA_REQUIRED",
    not (DEBUG or TESTING),
)

TRUST_REAL_IP_HEADER = flag("TRUST_REAL_IP_HEADER", False)


# ============================================================
# 4. PASSWORD AND AUTHENTICATION
# ============================================================

if TESTING:
    PASSWORD_HASHERS = [
        "django.contrib.auth.hashers.MD5PasswordHasher"
    ]

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    "accounts.backends.IdentifierBackend",
    "django.contrib.auth.backends.ModelBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


FACE_AUTH_KEY = env("FACE_AUTH_KEY")                                   # a Fernet key; empty derives one from SECRET_KEY

FACE_AUTO_THRESHOLD = float(env("FACE_AUTO_THRESHOLD", "0.40"))        # stricter than SFace's 0.363; tune with real photos

FACE_DUPLICATE_THRESHOLD = 0.45

FACE_CONSENT_VERSION = 1

FACE_MODEL_DIR = env("FACE_MODEL_DIR", str(BASE_DIR / "models"))

FACE_LIVENESS_MODE = env("FACE_LIVENESS_MODE", "log")     # "off", "log" or "enforce"
if TESTING:
    FACE_LIVENESS_MODE = "off"      # tests use fake photos; a leftover .env value must not change their result
                                    # (liveness tests set their own mode with override_settings)

FACE_ENFORCE = {p.strip() for p in env("FACE_ENFORCE").split(",") if p.strip()}

# ============================================================
# 5. DATABASE
# ============================================================

DATABASE_URL = env("DATABASE_URL")

if DATABASE_URL:
    DATABASES = {
        "default": {
            **dj_database_url.parse(
                DATABASE_URL,
                conn_max_age=0 if TESTING else 60,
                conn_health_checks=True,
                ssl_require=True,
            ),
        }
    }

elif DEBUG or TESTING:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME", "klosadb"),
            "USER": env("DB_USER", "klosa"),
            "PASSWORD": env("DB_PASSWORD"),
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "5432"),
            "CONN_MAX_AGE": 0 if TESTING else 60,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": {
                "sslmode": env("DB_SSLMODE", "prefer"),
            },
        }
    }

else:
    raise ImproperlyConfigured(
        "DATABASE_URL must be configured."
    )
    
# ============================================================
# 6. CACHE AND SESSIONS
# ============================================================

REDIS_URL = env("REDIS_URL")

if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        }
    }

SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

SESSION_COOKIE_AGE = int(env("SESSION_IDLE_SECONDS", "900"))

SESSION_SAVE_EVERY_REQUEST = True

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG

CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG


# ============================================================
# 7. HTTPS AND SECURITY HEADERS
# ============================================================

SECURE_SSL_REDIRECT = not DEBUG

SECURE_REDIRECT_EXEMPT = [
    r"^healthz/$",
]

if not DEBUG:
    # Only trust this header when requests pass through
    # your trusted HTTPS reverse proxy.
    SECURE_PROXY_SSL_HEADER = (
        "HTTP_X_FORWARDED_PROTO",
        "https",
    )

# Keep HSTS disabled until the production domain and HTTPS
# configuration have been verified.
SECURE_HSTS_SECONDS = int(env("SECURE_HSTS_SECONDS", "0"))

SECURE_HSTS_INCLUDE_SUBDOMAINS = flag(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS", False
)

SECURE_HSTS_PRELOAD = False

SECURE_CONTENT_TYPE_NOSNIFF = True

SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

X_FRAME_OPTIONS = "DENY"


# ============================================================
# 8. IDENTITY AND ENCRYPTION
# ============================================================

IDENTITY_HASH_KEY = env("IDENTITY_HASH_KEY")

TOTP_ENCRYPTION_KEY = env("TOTP_ENCRYPTION_KEY")

# Retained pending confirmation that no other code uses it.
KYC_IDENTITY_HMAC_KEY = env("KYC_IDENTITY_HMAC_KEY")


# ============================================================
# 9. KYC
# ============================================================

KYC_MAX_UPLOAD = 5 * 1024 * 1024

BVN_API_URL = "https://api.withmono.com/v3/lookup/bvn/initiate"   # from your provider

BVN_API_KEY = env("BVN_API_KEY")

KYC_ADDRESS_REQUIRED = flag("KYC_ADDRESS_REQUIRED", True)

KYC_EMAIL_REQUIRED = flag("KYC_EMAIL_REQUIRED", True)

KYC_FACE_REQUIRED = flag("KYC_FACE_REQUIRED", True)      # Tier 2 needs a passed face check

KYC_MANUAL_ID_NEEDS_FACE = flag("KYC_MANUAL_ID_NEEDS_FACE", True)

# ============================================================
# 10. FILE UPLOADS AND PRIVATE STORAGE
# ============================================================

if DEBUG:
    FILE_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024

    FILE_UPLOAD_HANDLERS = [
        "django.core.files.uploadhandler.MemoryFileUploadHandler"
    ]
else:
    FILE_UPLOAD_MAX_MEMORY_SIZE = 2_621_440

DATA_UPLOAD_MAX_MEMORY_SIZE = 8 * 1024 * 1024

PRIVATE_MEDIA_ROOT = Path(
    env(
        "PRIVATE_MEDIA_ROOT",
        str(BASE_DIR.parent / "private_media"),
    )
).expanduser()

MEDIA_ROOT = Path(
    env("MEDIA_ROOT", str(BASE_DIR / "media"))
).expanduser()


# ============================================================
# 11. PROVIDERS AND EXTERNAL SERVICES
# ============================================================

# Termii (accounts/sms_termii.py), the fallback SMS provider behind KudiSMS
TERMII_API_KEY = env("TERMII_API_KEY")
TERMII_SENDER_ID = env("TERMII_SENDER_ID", "N-Alert")    # 3 to 11 characters; "N-Alert" is Termii's shared DND-route sender
TERMII_CHANNEL = env("TERMII_CHANNEL", "dnd")            # "dnd" for OTPs and alerts (reaches DND numbers), or "generic" (promotional)
TERMII_BASE_URL = env("TERMII_BASE_URL", "https://api.ng.termii.com")   # use the base URL on your Termii dashboard if it differs
TERMII_DAILY_CAP = int(env("TERMII_DAILY_CAP", "500"))

# KudiSMS is the primary SMS provider because it shows the Klosa sender ID. It is used whenever KUDISMS_API_KEY
# and KUDISMS_SENDER_ID are set. Set KUDISMS_ENABLED=false to switch it off without removing the keys; Termii
# then sends everything.
KUDISMS_ENABLED = flag("KUDISMS_ENABLED", True)

# SMS_BACKEND: one dotted path, or several separated by commas (tried in order, the next one only when the
# one before fails). Unless SMS_BACKEND is set explicitly, the chain is built from what is configured:
#   KudiSMS + Termii              -> "accounts.sms_kudi.send,accounts.sms_termii.send"   (Termii only if Kudi fails)
#   KudiSMS only                  -> "accounts.sms_kudi.send"
#   Termii only (Kudi off/unset)  -> "accounts.sms_termii.send"
#   neither                       -> "console"
_default_sms_chain = []
if KUDISMS_ENABLED and env("KUDISMS_API_KEY") and env("KUDISMS_SENDER_ID"):
    _default_sms_chain.append("accounts.sms_kudi.send")
if TERMII_API_KEY:
    _default_sms_chain.append("accounts.sms_termii.send")

# Brevo is used for email only (accounts/brevo_backend.py) and Infobip is no longer used. If an old SMS_BACKEND
# value on the server still lists either of them, they are dropped here instead of sending a customer's code
# through them. Should that leave nothing, the chain built above is used.
_RETIRED_SMS_BACKENDS = {"accounts.sms_brevo.send", "accounts.sms_infobip.send"}
_chosen_sms_chain = [b.strip() for b in env("SMS_BACKEND", "").split(",")
                     if b.strip() and b.strip() not in _RETIRED_SMS_BACKENDS]
SMS_BACKEND = ",".join(_chosen_sms_chain or _default_sms_chain) or "console"

# KudiSMS (accounts/sms_kudi.py)
KUDISMS_API_KEY = env("KUDISMS_API_KEY")
KUDISMS_SENDER_ID = env("KUDISMS_SENDER_ID", "")         # an APPROVED sender ID, 11 characters or fewer
KUDISMS_ROUTE = env("KUDISMS_ROUTE", "corporate")        # "corporate" for OTPs and alerts (reaches DND), or "sms" (promotional)
KUDISMS_GATEWAY = env("KUDISMS_GATEWAY", "2")            # only used by the "sms" route
KUDISMS_DAILY_CAP = int(env("KUDISMS_DAILY_CAP", "500"))
KUDISMS_BASE_URL = env("KUDISMS_BASE_URL", "https://my.kudisms.net/api")

# Fail at startup, not on the first customer's sign-up, if Kudi is switched on but not set up.
if "sms_kudi" in SMS_BACKEND and not (DEBUG or TESTING):
    if not KUDISMS_API_KEY:
        raise ImproperlyConfigured("KUDISMS_API_KEY is not set.")
    if not KUDISMS_SENDER_ID or len(KUDISMS_SENDER_ID) > 11:
        raise ImproperlyConfigured("KUDISMS_SENDER_ID must be set, 11 characters or fewer.")
    if KUDISMS_ROUTE not in ("corporate", "sms"):
        raise ImproperlyConfigured('KUDISMS_ROUTE must be "corporate" or "sms".')

# Same for Termii.
if "sms_termii" in SMS_BACKEND and not (DEBUG or TESTING):
    if not TERMII_API_KEY:
        raise ImproperlyConfigured("TERMII_API_KEY is not set.")
    if not 3 <= len(TERMII_SENDER_ID) <= 11:
        raise ImproperlyConfigured("TERMII_SENDER_ID must be 3 to 11 characters.")
    if TERMII_CHANNEL not in ("dnd", "generic"):
        raise ImproperlyConfigured('TERMII_CHANNEL must be "dnd" or "generic".')

BILLER_PROVIDER = env(
    "BILLER_PROVIDER",
    "biller.providers.vtpass.VTpassProvider"
)

# Bills through VTpass: set BILLER_PROVIDER=biller.providers.vtpass.VTpassProvider
# VTPASS_ENV stays "sandbox" (no real money) until you deliberately set it to "live".
VTPASS_ENV = env("VTPASS_ENV", "sandbox").strip().lower()
VTPASS_API_KEY = env("VTPASS_API_KEY")
VTPASS_PUBLIC_KEY = env("VTPASS_PUBLIC_KEY")
VTPASS_SECRET_KEY = env("VTPASS_SECRET_KEY")
VTPASS_DISABLED = env("VTPASS_DISABLED", "")             # VTpass service IDs to hide, e.g. spectranet,smile-direct

CASHIER_PROVIDER = env(
    "CASHIER_PROVIDER",
    "cashier.providers.paystack.PaystackProvider",
)

CARDS_ISSUER = env(
    "CARDS_ISSUER",
    "cards.issuer.MockIssuer",
)

CASHIER_WEBHOOK_SECRET = env("CASHIER_WEBHOOK_SECRET")

CARDS_WEBHOOK_SECRET = env("CARDS_WEBHOOK_SECRET")

PAYSTACK_SECRET_KEY = env("PAYSTACK_SECRET_KEY")

CASHIER_ALLOW_MOCK_PAYPAGE = flag(
    "CASHIER_ALLOW_MOCK_PAYPAGE", DEBUG
)

CARDS_ALLOW_SIMULATOR = flag(
    "CARDS_ALLOW_SIMULATOR", DEBUG
)

CASHIER_WITHDRAW_MIN_TIER = 1

CASHIER_FALLBACK_EMAIL_DOMAIN = env(
    "CASHIER_FALLBACK_EMAIL_DOMAIN",
    "customers.eklosa.com",
)

CASHIER_INBOUND_TRANSFERS = flag(
    "CASHIER_INBOUND_TRANSFERS", False
)

ALLOW_EXTERNAL_TRANSFERS = flag(
    "ALLOW_EXTERNAL_TRANSFERS", False
)

KLOSA_BANK_CODE = env("KLOSA_BANK_CODE", "999")

COMPANY_BANK = {"bank": env("COMPANY_BANK_NAME"), "name": env("COMPANY_ACCOUNT_NAME"), "number": env("COMPANY_ACCOUNT_NUMBER")}


# ============================================================
# 12. CREDIT FACILITY
# ============================================================

CREDIT_MIN_ACCOUNT_AGE_DAYS = int(
    env("CREDIT_MIN_ACCOUNT_AGE_DAYS", "30")
)

CREDIT_MIN_BALANCE = env("CREDIT_MIN_BALANCE", "10000")

CREDIT_P2P_SINGLE = "50000"    # max per credit-card payment to a person

CREDIT_P2P_DAILY = "100000"    # max per day by credit card


# ============================================================
# 13. WELCOME BONUS
# ============================================================

WELCOME_BONUS_ENABLED = flag("WELCOME_BONUS_ENABLED", True)

WELCOME_BONUS_AMOUNT = Decimal(
    env("WELCOME_BONUS_AMOUNT", "200000")
)

WELCOME_BONUS_BUDGET = Decimal(
    env("WELCOME_BONUS_BUDGET", "2000000000")
)

# Pay welcome bonuses from the standalone bonus fund (funding app) instead of WELCOME_BONUS_BUDGET.
# Switch this on only after the fund has a verified balance: with an empty fund, no bonus is paid.
WELCOME_BONUS_USE_FUND = flag("WELCOME_BONUS_USE_FUND", False)

ASSETFUND_TOTAL_CAP = "1000000000"


# ============================================================
# 14. APPLICATION DEFINITION
# ============================================================

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django.contrib.sites", 
    "django.contrib.sitemaps",

    "accounts",
    "transactions",
    "cards",
    "transfers",
    "beneficiary",
    "funding",
    "biller",
    "savings",
    "cashier",
    "treasury",
    "backoffice",
    "notices",
    "face_auth",
    'assetfund',
    'public',

    "fontawesomefree",
]

SITE_ID = 1

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "accounts.security.SecurityHeadersMiddleware",
    "public.middleware.NoIndexMiddleware",
    "accounts.security.RealIPMiddleware",

    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",

    "accounts.security.StaffTwoFactorMiddleware",
    "accounts.middleware.ForcePasswordChangeMiddleware",
    "accounts.security.FeatureGateMiddleware",

    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "bank.urls"

WSGI_APPLICATION = "bank.wsgi.application"


# ============================================================
# 15. TEMPLATES
# ============================================================

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "notices.context.unread",
                "accounts.security.features",
            ],
        },
    },
]


# ============================================================
# 16. STATIC FILES
# ============================================================

STATIC_URL = "/static/"

STATIC_ROOT = BASE_DIR / "staticfiles"

STATICFILES_DIRS = [
    BASE_DIR / "static",
]

LOGIN_URL = "/accounts/login/"

LOGIN_REDIRECT_URL = "/accounts/"


# ============================================================
# 17. EMAIL
# ============================================================

BREVO_API_KEY = env("BREVO_API_KEY")

# Brevo over HTTPS (accounts/brevo_backend.py). Render blocks SMTP, so SMTP is only the last fallback.
# On Render, do NOT set an EMAIL_BACKEND variable unless you want to override this.
EMAIL_BACKEND = env(
    "EMAIL_BACKEND",
    "accounts.brevo_backend.BrevoBackend" if BREVO_API_KEY
    else "django.core.mail.backends.console.EmailBackend" if (DEBUG or TESTING)
    else "django.core.mail.backends.smtp.EmailBackend",
)

DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL",
    "Klosa <no-reply@eklosa.com>",
)


EMAIL_HOST = env("EMAIL_HOST")

EMAIL_PORT = int(env("EMAIL_PORT", "587"))

EMAIL_USE_TLS = flag("EMAIL_USE_TLS", True)

EMAIL_USE_SSL = flag("EMAIL_USE_SSL", False)

EMAIL_HOST_USER = env("EMAIL_HOST_USER")

EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")

EMAIL_TIMEOUT = int(env("EMAIL_TIMEOUT", "10"))


# ============================================================
# 18. WEBAUTHN / PASSKEYS
# ============================================================

WEBAUTHN_RP_ID = env("WEBAUTHN_RP_ID", "localhost")

WEBAUTHN_RP_NAME = env(
    "WEBAUTHN_RP_NAME",
    "Klosa Bank",
)

WEBAUTHN_ORIGIN = env(
    "WEBAUTHN_ORIGIN",
    "http://localhost:8000",
)


# ============================================================
# 19. INTERNATIONALIZATION
# ============================================================

LANGUAGE_CODE = "en-us"

TIME_ZONE = "Africa/Lagos"

USE_I18N = True

USE_TZ = True


# ============================================================
# 20. DEFAULT MODEL FIELD
# ============================================================

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# ============================================================
# 21. LOGGING
# ============================================================

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,

    "formatters": {
        "standard": {
            "format": (
                "%(asctime)s %(levelname)s "
                "%(name)s %(message)s"
            ),
        },
    },

    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },

    "root": {
        "handlers": ["console"],
        "level": env("LOG_LEVEL", "INFO"),
    },

    "loggers": {
        "security": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },

        "kyc.audit": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}


MEDIA_URL = "/media/"


# ===========================================================
# 22.  GOOGLE 
#==========================================================

GOOGLE_SITE_VERIFICATION = env("GOOGLE_SITE_VERIFICATION")      # the token Search Console gives you, optional