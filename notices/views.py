from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import Notification


@login_required
def inbox(request):
    return render(request, "notices/inbox.html", {"items": Notification.objects.filter(user=request.user)[:60]})


@login_required
def open_notice(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    if n.read_at is None:
        n.read_at = timezone.now()
        n.save(update_fields=["read_at"])
    if n.link.startswith("/") and not n.link.startswith("//"):
        return redirect(n.link)
    return redirect("notices:list")


@login_required
@require_POST
def read_all(request):
    Notification.objects.filter(user=request.user, read_at__isnull=True).update(read_at=timezone.now())
    return redirect("notices:list")

@login_required
@require_GET
@never_cache
def poll(request):
    """Tiny JSON endpoint the page asks every few seconds: the unread count, the newest id, and
    anything newer than the id the browser last saw (so it knows when to play the sound)."""
    mine = Notification.objects.filter(user=request.user)
    latest = mine.order_by("-pk").values_list("pk", flat=True).first() or 0
    try:
        after = int(request.GET.get("after", ""))
    except ValueError:
        after = None
    new = []
    if after is not None:
        now = timezone.now()
        for n in mine.filter(pk__gt=after).order_by("pk")[:5]:
            new.append({"id": n.pk, "level": n.level, "age": int((now - n.created_at).total_seconds())})
    return JsonResponse({"unread": mine.filter(read_at__isnull=True).count(), "latest": latest, "new": new})
