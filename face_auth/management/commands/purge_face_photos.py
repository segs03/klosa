"""Delete face photos we no longer need. Run daily:  python manage.py purge_face_photos

Keeps: photos of checks still waiting for a person to review.
Deletes: photos of decided checks older than FACE_PHOTO_RETENTION_DAYS (default 30, or --days), photos of checks
that were never finished (expired or abandoned for a day), and any liveness-burst photos.
Only the files and their paths are removed; the session and its decision stay for the audit trail.
A file that cannot be deleted keeps its record, so the next run tries it again.
Use --dry-run to see what would go.
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from face_auth import service
from face_auth.models import FaceFrame


class Command(BaseCommand):
    help = "Delete stored face photos past their retention period."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, help="retention in days (default FACE_PHOTO_RETENTION_DAYS, or 30)")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **opts):
        days = opts["days"] if opts["days"] is not None else int(getattr(settings, "FACE_PHOTO_RETENTION_DAYS", 30))
        if days < 1:
            raise CommandError("--days must be at least 1.")
        now = timezone.now()
        cutoff, abandoned = now - timedelta(days=days), now - timedelta(days=1)
        storage = service.storage            # the same storage that saved the photos

        decided = FaceFrame.objects.filter(session__status__in=("passed", "failed"), session__decided_at__lt=cutoff)
        unfinished = FaceFrame.objects.filter(session__status__in=("capturing", "expired"),
                                              session__created_at__lt=abandoned)
        frames = (decided | unfinished).exclude(path="", burst=[]).distinct()

        count = files = failed = 0
        for frame in frames.iterator():
            names = ([frame.path] if frame.path else []) + list(frame.burst or [])
            count += 1
            if opts["dry_run"]:
                files += len(names)
                continue
            left = []
            for name in names:
                try:
                    storage.delete(name)
                except Exception:
                    left.append(name)
                    self.stderr.write(f"could not delete {name}")
            files += len(names) - len(left)
            if left:
                failed += 1
            # keep only what is still on disk, so the next run retries it
            FaceFrame.objects.filter(pk=frame.pk).update(
                path=frame.path if frame.path in left else "",
                burst=[n for n in (frame.burst or []) if n in left])
        verb = "would delete" if opts["dry_run"] else "deleted"
        note = f"; {failed} frame(s) could not be fully deleted and will be retried" if failed else ""
        self.stdout.write(f"{verb} {files} file(s) from {count} frame(s) (retention {days} days){note}")
