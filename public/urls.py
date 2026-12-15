from django.conf import settings
from django.urls import path
from django.views.generic import RedirectView

from . import views

app_name = "public"

urlpatterns = [
    path("", views.home, name="home"),
    path("about/", views.page, {"key": "about"}, name="about"),
    path("security/", views.page, {"key": "security"}, name="security"),
    path("contact/", views.page, {"key": "contact"}, name="contact"),
    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", views.sitemap, name="sitemap"),
    # Google asks for /favicon.ico by default and was getting a 404, so it showed a grey globe next to the result.
    path("favicon.ico", RedirectView.as_view(url=settings.STATIC_URL + "images/klosa-192.png", permanent=True)),
]
