from django.conf import settings
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path
from django.views.generic import TemplateView

from accounts.security import healthz
from public.sitemaps import PublicSitemap

sitemaps = {"public": PublicSitemap}

urlpatterns = [
    path("", include("public.urls")),

    # SEO
    path("sitemap.xml", sitemap, {"sitemaps": sitemaps}, name="sitemap"),
    path("robots.txt", TemplateView.as_view(
        template_name="robots.txt", content_type="text/plain")),

    path("accounts/", include("accounts.urls")),
    path("transfers/", include("transfers.urls")),
    path("beneficiary/", include("beneficiary.urls")),
    path("transactions/", include("transactions.urls")),
    path("funding/", include("funding.urls")),
    path("cards/", include("cards.urls")),
    path("savings/", include("savings.urls")),
    path("bills/", include("biller.urls")),
    path("cash/", include("cashier.urls")),
    path("treasury/", include("treasury.urls")),
    path("staff/", include("backoffice.urls")),
    path("notifications/", include("notices.urls")),
    path("face/", include("face_auth.urls")),
    path("assets/", include("assetfund.urls")),
    path("healthz/", healthz),
    path(settings.ADMIN_URL, admin.site.urls),
]