import logging
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from face_auth import service
from face_auth.models import FaceFrame

log = logging.getLogger("face_auth")
ABANDONED_AFTER = timedelta(days=2)


class Command(BaseCommand):
    help = ("Delete stored face photos 30 days after the decision (change it with --days or FACE_PHOTO_RETENTION_DAYS), "
            "and photos from checks that were never finished after 2 days. Checks waiting for staff are never touched. "
            "Run it daily.")

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int)
        parser.add_argument("--dry-run", action="store_true", help="Count what would be deleted and change nothing.")

    def handle(self, *args, **opts):
        days = opts["days"] if opts["days"] is not None else int(getattr(settings, "FACE_PHOTO_RETENTION_DAYS", 30))
        if days < 1:
            raise CommandError("--days must be at least 1.")
        now = timezone.now()
        decided = Q(session__decided_at__lt=now - timedelta(days=days))
        abandoned = Q(session__decided_at__isnull=True, session__status__in=("capturing", "expired"),
                      session__created_at__lt=now - ABANDONED_AFTER)
        removed = failed = 0
        for frame in FaceFrame.objects.exclude(path="").filter(decided | abandoned).iterator():
            if opts["dry_run"]:
                removed += 1
                continue
            try:
                for name in list(getattr(frame, "burst", None) or []) + [frame.path]:
                    service.storage.delete(name)
            except Exception:
                failed += 1
                log.exception("Could not delete the photos of face frame %s", frame.pk)
                continue                                    # keep the record so the next run tries again
            changes = {"path": ""}
            if hasattr(frame, "burst"):
                changes["burst"] = []
            FaceFrame.objects.filter(pk=frame.pk).update(**changes)
            removed += 1
        self.stdout.write(f"{'Would delete' if opts['dry_run'] else 'Deleted'} the photos of {removed} frame(s). Failed: {failed}.")
