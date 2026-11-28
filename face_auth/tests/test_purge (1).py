import hashlib
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from .. import service as fa
from ..models import FaceFrame, FaceSession
from .helpers import SETTINGS, FakeStorage, make_user


@override_settings(**SETTINGS)
class PurgeFacePhotosTests(TestCase):
    def setUp(self):
        self.u = make_user("purge")
        self.store = FakeStorage()
        patcher = mock.patch.object(fa, "storage", self.store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def frame(self, name, status, decided_days=None, created_days=0):
        now = timezone.now()
        s = FaceSession.objects.create(
            user=self.u, purpose="login", prompts=["smile", "left", "open"], nonce_hash="n", expires_at=now, status=status,
            decided_at=None if decided_days is None else now - timedelta(days=decided_days))
        FaceSession.objects.filter(pk=s.pk).update(created_at=now - timedelta(days=created_days))
        self.store.files[name] = b"jpeg"
        return FaceFrame.objects.create(session=s, step=0, path=name, sha256=hashlib.sha256(name.encode()).hexdigest())

    def run_purge(self, *args):
        out = StringIO()
        call_command("purge_face_photos", *args, stdout=out)
        return out.getvalue()

    def path(self, frame):
        return FaceFrame.objects.get(pk=frame.pk).path

    def test_old_decided_photos_are_deleted_and_recent_ones_kept(self):
        old, recent = self.frame("old.jpg", "passed", decided_days=31), self.frame("recent.jpg", "failed", decided_days=5)
        self.run_purge()
        self.assertEqual((self.path(old), "old.jpg" in self.store.files), ("", False))
        self.assertEqual((self.path(recent), "recent.jpg" in self.store.files), ("recent.jpg", True))

    def test_checks_waiting_for_staff_are_never_touched(self):
        waiting = self.frame("wait.jpg", "review", created_days=90)
        self.run_purge()
        self.assertEqual((self.path(waiting), "wait.jpg" in self.store.files), ("wait.jpg", True))

    def test_unfinished_checks_are_cleaned_after_two_days(self):
        stale, fresh = self.frame("stale.jpg", "capturing", created_days=3), self.frame("fresh.jpg", "capturing", created_days=1)
        self.run_purge()
        self.assertEqual(self.path(stale), "")
        self.assertEqual(self.path(fresh), "fresh.jpg")

    def test_days_option_and_dry_run(self):
        frame = self.frame("ten.jpg", "passed", decided_days=10)
        self.assertIn("Would delete the photos of 1", self.run_purge("--days", "7", "--dry-run"))
        self.assertEqual(self.path(frame), "ten.jpg")
        self.run_purge("--days", "7")
        self.assertEqual(self.path(frame), "")

    def test_a_bad_number_of_days_is_refused(self):
        with self.assertRaises(CommandError):
            self.run_purge("--days", "0")

    def test_a_failed_delete_keeps_the_record_for_the_next_run(self):
        frame = self.frame("stuck.jpg", "passed", decided_days=40)
        self.store.delete = mock.Mock(side_effect=OSError("disk error"))
        with self.assertLogs("face_auth", level="ERROR"):
            self.assertIn("Failed: 1", self.run_purge())
        self.assertEqual(self.path(frame), "stuck.jpg")
