"""Delete face photos we no longer need. Run daily (Render cron job):  python manage.py purge_face_photos

Keeps: photos of checks still waiting for a person to review.
Deletes: photos of decided checks older than FACE_PHOTO_RETENTION_DAYS (default 30), photos of checks that were
never finished (expired or abandoned), and any liveness-burst photos left behind.
Only the files and their paths are removed; the session and its decision stay for the audit trail.
Use --dry-run to see what would go.
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.storage import PrivateStorage
from face_auth import liveness
from face_auth.models import FaceFrame


class Command(BaseCommand):
    help = "Delete stored face photos past their retention period."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **opts):
        days = int(getattr(settings, "FACE_PHOTO_RETENTION_DAYS", 30))
        cutoff = timezone.now() - timedelta(days=days)
        abandoned = timezone.now() - timedelta(days=1)
        storage = PrivateStorage()

        decided = FaceFrame.objects.filter(session__status__in=("passed", "failed"), session__decided_at__lt=cutoff)
        unfinished = FaceFrame.objects.filter(session__status__in=("capturing", "expired"),
                                              session__created_at__lt=abandoned)
        frames = (decided | unfinished).exclude(path="", burst=[]).distinct()

        count = files = 0
        for frame in frames.iterator():
            names = ([frame.path] if frame.path else []) + list(frame.burst or [])
            files += len(names)
            count += 1
            if opts["dry_run"]:
                continue
            for name in names:
                try:
                    storage.delete(name)
                except Exception:
                    self.stderr.write(f"could not delete {name}")
            FaceFrame.objects.filter(pk=frame.pk).update(path="", burst=[])
        verb = "would delete" if opts["dry_run"] else "deleted"
        self.stdout.write(f"{verb} {files} file(s) from {count} frame(s) (retention {days} days)")
