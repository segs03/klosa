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

    def frame(self, name, status, decided_days=None, created_days=0, burst=None):
        now = timezone.now()
        s = FaceSession.objects.create(
            user=self.u, purpose="login", prompts=["smile", "left", "open"], nonce_hash="n", expires_at=now, status=status,
            decided_at=None if decided_days is None else now - timedelta(days=decided_days))
        FaceSession.objects.filter(pk=s.pk).update(created_at=now - timedelta(days=created_days))
        for stored in [name] + list(burst or []):
            self.store.files[stored] = b"jpeg"
        return FaceFrame.objects.create(session=s, step=0, path=name, burst=list(burst or []),
                                        sha256=hashlib.sha256(name.encode()).hexdigest())

    def run_purge(self, *args):
        out, err = StringIO(), StringIO()
        call_command("purge_face_photos", *args, stdout=out, stderr=err)
        self.err = err.getvalue()
        return out.getvalue()

    def stored(self, frame):
        row = FaceFrame.objects.get(pk=frame.pk)
        return row.path, row.burst

    def test_old_decided_photos_are_deleted_and_recent_ones_kept(self):
        old, recent = self.frame("old.jpg", "passed", decided_days=31), self.frame("recent.jpg", "failed", decided_days=5)
        self.run_purge()
        self.assertEqual((self.stored(old)[0], "old.jpg" in self.store.files), ("", False))
        self.assertEqual((self.stored(recent)[0], "recent.jpg" in self.store.files), ("recent.jpg", True))

    def test_checks_waiting_for_staff_are_never_touched(self):
        waiting = self.frame("wait.jpg", "review", created_days=90)
        self.run_purge()
        self.assertEqual((self.stored(waiting)[0], "wait.jpg" in self.store.files), ("wait.jpg", True))

    def test_unfinished_checks_are_cleaned_after_a_day(self):
        stale, fresh = self.frame("stale.jpg", "capturing", created_days=3), self.frame("fresh.jpg", "capturing", created_days=0)
        self.run_purge()
        self.assertEqual(self.stored(stale)[0], "")
        self.assertEqual(self.stored(fresh)[0], "fresh.jpg")

    def test_burst_photos_are_deleted_with_the_main_one(self):
        old = self.frame("main.jpg", "passed", decided_days=40, burst=["b0.jpg", "b1.jpg"])
        self.assertIn("deleted 3 file(s) from 1 frame(s)", self.run_purge())
        self.assertEqual(self.stored(old), ("", []))
        self.assertEqual(self.store.files, {})

    def test_days_option_and_dry_run(self):
        frame = self.frame("ten.jpg", "passed", decided_days=10)
        self.assertIn("would delete 1 file(s) from 1 frame(s)", self.run_purge("--days", "7", "--dry-run"))
        self.assertEqual(self.stored(frame)[0], "ten.jpg")
        self.run_purge("--days", "7")
        self.assertEqual(self.stored(frame)[0], "")

    def test_a_bad_number_of_days_is_refused(self):
        with self.assertRaises(CommandError):
            self.run_purge("--days", "0")

    def test_a_failed_delete_keeps_the_record_for_the_next_run(self):
        frame = self.frame("stuck.jpg", "passed", decided_days=40)
        self.store.delete = mock.Mock(side_effect=OSError("disk error"))
        self.assertIn("could not be fully deleted", self.run_purge())
        self.assertIn("could not delete stuck.jpg", self.err)
        self.assertEqual(self.stored(frame)[0], "stuck.jpg")

    def test_only_the_files_that_failed_are_kept_for_a_retry(self):
        frame = self.frame("main.jpg", "passed", decided_days=40, burst=["b0.jpg", "b1.jpg"])

        def flaky(name):
            if name == "b1.jpg":
                raise OSError("disk error")
            self.store.files.pop(name, None)

        self.store.delete = flaky
        self.run_purge()
        self.assertEqual(self.stored(frame), ("", ["b1.jpg"]))
        self.store.delete = lambda name: self.store.files.pop(name, None)      # the disk works again
        self.run_purge()
        self.assertEqual(self.stored(frame), ("", []))
        self.assertEqual(self.store.files, {})
