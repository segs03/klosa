from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from accounts.security import healthz

urlpatterns = [
    path("", include("public.urls")),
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