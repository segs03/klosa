from django.urls import path

from . import views

app_name = "public"

urlpatterns = [
    path("", views.home, name="home"),
    path("about/", views.page, {"key": "about"}, name="about"),
    path("security/", views.page, {"key": "security"}, name="security"),
    path("contact/", views.page, {"key": "contact"}, name="contact"),
    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", views.sitemap, name="sitemap"),
]