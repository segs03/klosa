from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_safe

from . import pages, seo


def home(request):
    if request.user.is_authenticated:
        return redirect("accounts:home")
    return render(request, "public/home.html", seo.page_context(pages.HOME, jsonld=seo.jsonld()))


def page(request, key):
    p = pages.PAGES[key]
    # about/security/contact each have a designed template (public/<key>.html)
    return render(request, f"public/{key}.html",
                  seo.page_context(p, heading=p["heading"], paragraphs=p["paragraphs"], **pages.CONTACT))


@require_safe
def robots(request):
    return HttpResponse(seo.robots_txt(), content_type="text/plain")


@require_safe
def sitemap(request):
    return HttpResponse(seo.sitemap_xml(), content_type="application/xml")
