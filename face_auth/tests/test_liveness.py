import hashlib
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from .. import engine, liveness, service as fa
from ..models import FaceFrame
from .helpers import SETTINGS, FakeStorage, make_account, make_user, session


def pose(**kw):
    base = dict(smile=0.0, blink=0.0, open=0.0, yaw=0.0, pitch=0.5, face=0.4, sharp=120.0)
    base.update(kw)
    return base


def series(key, values):
    return [pose(**{key: v}) for v in values]


SMILE = [0.05, 0.07, 0.2, 0.4, 0.6, 0.75, 0.8, 0.8, 0.8, 0.8]
LEFT = [0.0, 0.02, 0.05, 0.1, 0.2, 0.3, 0.3, 0.3, 0.3, 0.3]
OPEN = [0.02, 0.03, 0.1, 0.3, 0.6, 0.7, 0.7, 0.7, 0.7, 0.7]


class JudgeStepTests(SimpleTestCase):
    def test_every_prompt_has_a_signal_and_a_threshold(self):
        self.assertEqual(set(liveness.METRIC), set(engine.RULES))
        self.assertEqual(set(liveness.MIN_DELTA), set(engine.RULES))

    def test_a_real_movement_passes(self):
        issues, delta = liveness.judge_step("smile", series("smile", SMILE))
        self.assertEqual(issues, [])
        self.assertGreater(delta, 0.6)

    def test_a_still_photo_does_not_move(self):
        issues, delta = liveness.judge_step("smile", series("smile", [0.8] * 10))   # already smiling in every frame
        self.assertEqual(issues, ["no_movement"])
        self.assertEqual(delta, 0.0)

    def test_every_prompt_is_judged_by_its_own_movement(self):
        cases = {"smile": ("smile", SMILE), "open": ("open", OPEN), "left": ("yaw", LEFT),
                 "right": ("yaw", [-v for v in LEFT]), "blink": ("blink", SMILE), "up": ("pitch", [0.5, 0.5, 0.48, 0.45, 0.4, 0.3, 0.3, 0.3, 0.3, 0.3])}
        for prompt, (key, values) in cases.items():
            with self.subTest(prompt=prompt):
                self.assertEqual(liveness.judge_step(prompt, series(key, values))[0], [], prompt)
                self.assertIn("no_movement", liveness.judge_step(prompt, series(key, [values[-1]] * 10))[0], prompt)

    def test_turning_the_wrong_way_is_not_movement(self):
        issues, _ = liveness.judge_step("right", series("yaw", LEFT))              # asked to turn right, turned left
        self.assertIn("no_movement", issues)

    def test_too_few_photos(self):
        self.assertIn("too_few_frames", liveness.judge_step("smile", series("smile", SMILE[:3]))[0])
        self.assertIn("too_few_frames", liveness.judge_step("smile", [])[0])

    def test_the_face_must_stay_readable(self):
        poses = series("smile", SMILE)
        for i in range(2, 9):
            poses[i] = None
        self.assertIn("face_lost", liveness.judge_step("smile", poses)[0])

    def test_one_lost_photo_is_fine(self):
        poses = series("smile", SMILE)
        poses[3] = None
        self.assertEqual(liveness.judge_step("smile", poses)[0], [])

    def test_the_same_photo_repeated_is_caught(self):
        blobs = [b"same"] * 5 + [b"a", b"b", b"c", b"d", b"e"]
        self.assertIn("duplicate_frames", liveness.judge_step("smile", series("smile", SMILE), blobs)[0])
        distinct = [bytes([i]) * 10 for i in range(10)]
        self.assertNotIn("duplicate_frames", liveness.judge_step("smile", series("smile", SMILE), distinct)[0])


class ModeTests(SimpleTestCase):
    def test_default_is_off_and_bad_values_fall_back_to_log(self):
        from django.conf import settings
        with override_settings():
            if hasattr(settings, "FACE_LIVENESS_MODE"):
                del settings.FACE_LIVENESS_MODE
            self.assertEqual(liveness.mode(), "off")
        with override_settings(FACE_LIVENESS_MODE=" Enforce "):
            self.assertEqual(liveness.mode(), "enforce")
        with override_settings(FACE_LIVENESS_MODE="enforced"):
            self.assertEqual(liveness.mode(), "enforce")                              # a typo must not switch it off


class BurstStorageTests(SimpleTestCase):
    def test_only_usable_photos_are_kept_and_at_most_nine(self):
        store = FakeStorage()
        good = b"\xff\xd8\xff" + b"x" * 1000
        names = liveness.save_burst(store, "face/a.jpg", [good, b"tiny", b"\x00" * 1000, good * 400] + [good] * 12)
        self.assertEqual(len(names), 6)                                           # only the first nine count; 3 of those are unusable
        self.assertTrue(all(n.startswith("face/a.jpg.b") for n in names))
        liveness.delete_burst(store, names)
        self.assertEqual(store.files, {})

    def test_nothing_sent_means_nothing_stored(self):
        self.assertEqual(liveness.save_burst(FakeStorage(), "x", None), [])


class FakeEngine:
    """Maps each stored photo to the pose we want the engine to 'read' from it."""
    def __init__(self, table):
        self.table = table

    def poses(self, blobs):
        return [self.table[b] for b in blobs]


@override_settings(**SETTINGS)
class CheckTests(TestCase):
    def setUp(self):
        self.u = make_user("live")
        make_account(self.u)
        self.store = FakeStorage()

    def build(self, steps):
        """steps: three lists of poses (burst then main photo). Returns (session, engine)."""
        s, table = session(self.u, "signup"), {}
        for step, poses in enumerate(steps):
            names = []
            for i, p in enumerate(poses):
                name, blob = f"s{step}-{i}.jpg", f"{step}-{i}".encode()
                self.store.files[name] = blob
                table[blob] = p
                names.append(name)
            FaceFrame.objects.create(session=s, step=step, path=names[-1], burst=names[:-1],
                                     sha256=hashlib.sha256(names[-1].encode()).hexdigest())
        return s, FakeEngine(table)

    def live(self):
        return [series("smile", SMILE), series("yaw", LEFT), series("open", OPEN)]

    @override_settings(FACE_LIVENESS_MODE="off")
    def test_off_never_touches_the_engine(self):
        s, _ = self.build(self.live())
        boom = mock.Mock(poses=mock.Mock(side_effect=AssertionError("must not run")))
        self.assertIsNone(liveness.check(s, self.store, boom))

    @override_settings(FACE_LIVENESS_MODE="enforce")
    def test_enforce_lets_a_real_session_through(self):
        s, eng = self.build(self.live())
        self.assertIsNone(liveness.check(s, self.store, eng))

    @override_settings(FACE_LIVENESS_MODE="enforce")
    def test_enforce_blocks_stills(self):
        s, eng = self.build([series("smile", [0.8] * 10), series("yaw", [0.3] * 10), series("open", [0.7] * 10)])
        self.assertEqual(liveness.check(s, self.store, eng), liveness.TEXT)

    @override_settings(FACE_LIVENESS_MODE="log")
    def test_log_mode_reports_but_never_blocks(self):
        s, eng = self.build([series("smile", [0.8] * 10), series("yaw", [0.3] * 10), series("open", [0.7] * 10)])
        with self.assertLogs("face_auth", level="INFO") as logs:
            self.assertIsNone(liveness.check(s, self.store, eng))
        self.assertIn("no_movement", "\n".join(logs.output))

    @override_settings(FACE_LIVENESS_MODE="enforce")
    def test_enforce_blocks_a_session_with_no_burst(self):
        s, eng = self.build([[p] for p in (pose(smile=0.8), pose(yaw=0.3), pose(open=0.7))])   # old page: main photo only
        self.assertEqual(liveness.check(s, self.store, eng), liveness.TEXT)

    def test_a_crash_fails_closed_only_when_enforcing(self):
        s, _ = self.build(self.live())
        broken = mock.Mock(poses=mock.Mock(side_effect=RuntimeError("boom")))
        with override_settings(FACE_LIVENESS_MODE="enforce"):
            self.assertEqual(liveness.check(s, self.store, broken), liveness.DOWN)
        with override_settings(FACE_LIVENESS_MODE="log"):
            self.assertIsNone(liveness.check(s, self.store, broken))


@override_settings(**SETTINGS)
class FinishLivenessTests(TestCase):
    """finish() asks liveness.check before it enrols or passes anyone."""

    def setUp(self):
        self.u = make_user("fin2")
        make_account(self.u)
        for p in (mock.patch.object(fa, "_read_frames", return_value=[b"a", b"b", b"c"]),
                  mock.patch.object(fa, "_welcome"), mock.patch.object(engine, "available", return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def run_finish(self, verdict):
        from .helpers import vec
        s = session(self.u, "signup")
        with mock.patch.object(engine, "analyse", return_value=(vec(1), 0.9, "ok")), \
             mock.patch.object(fa.liveness, "check", return_value=verdict):
            return fa.finish(s.pk)

    def test_a_liveness_problem_fails_the_check(self):
        out = self.run_finish(liveness.TEXT)
        self.assertEqual((out.status, out.decided_by), ("failed", "auto"))
        self.assertIn(liveness.TEXT, out.reason)

    def test_no_problem_passes_as_before(self):
        self.assertEqual(self.run_finish(None).status, "passed")
