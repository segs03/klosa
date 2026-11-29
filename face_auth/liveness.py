"""Motion-based liveness for the face check.

While the customer follows each prompt, the browser sends a short burst of photos (see capture.html).
The server measures how the face moved across the burst. A printed photo, a still on a screen, or a script
that posts the same pictures again does not move, so it is caught.

This is NOT a certified presentation-attack detector. A live deepfake or a very good replay can still pass.
It stops the cheap attacks, and it gives you numbers to tune with before you decide whether to add a provider.

FACE_LIVENESS_MODE in settings:
    "off"      (default) nothing changes
    "log"      measure and write the result to the log; nobody is blocked
    "enforce"  a check with no movement fails
Run "log" on real phones first. The thresholds below are starting values.
"""
import hashlib
import logging
import math

from django.conf import settings
from django.core.files.base import ContentFile

log = logging.getLogger("face_auth")

MAX_BURST, MIN_BURST_BYTES, MAX_BURST_BYTES = 9, 500, 300 * 1024
MIN_FRAMES = 5            # photos per prompt, counting the main one
MIN_VALID, VALID_SHARE = 4, 0.6     # photos with exactly one readable face
MIN_DELTA = {"smile": 0.25, "blink": 0.35, "open": 0.25, "left": 0.10, "right": 0.10, "up": 0.08}
BLOCKING = {"too_few_frames", "face_lost", "duplicate_frames", "no_movement"}
TEXT = "We could not see you move naturally. Try again in good light and follow each prompt."
DOWN = "The liveness check could not run. Try again later."


def _yaw(p):
    from . import engine
    return -p["yaw"] if engine.FLIP else p["yaw"]


# One number per prompt that rises as the customer does what was asked (same signs as engine.RULES).
METRIC = {"smile": lambda p: p["smile"], "blink": lambda p: p["blink"], "open": lambda p: p["open"],
          "left": _yaw, "right": lambda p: -_yaw(p), "up": lambda p: -p["pitch"]}


def mode():
    value = str(getattr(settings, "FACE_LIVENESS_MODE", "off")).strip().lower()
    if value in ("off", "log", "enforce"):
        return value
    log.error("FACE_LIVENESS_MODE=%r is not valid. Using 'enforce' (fail closed).", value)
    return "enforce"


# ------------------------------------------------------------------ storing the burst
def save_burst(storage, base_name, blobs):
    """Keep the usable burst photos next to the main one. Returns the stored names."""
    names = []
    for i, data in enumerate((blobs or [])[:MAX_BURST]):
        if MIN_BURST_BYTES <= len(data) <= MAX_BURST_BYTES and data.startswith(b"\xff\xd8\xff"):
            names.append(storage.save(f"{base_name}.b{i}.jpg", ContentFile(data)))
    return names


def delete_burst(storage, names):
    for name in names or []:
        try:
            storage.delete(name)
        except Exception:
            log.warning("Could not delete burst photo %s", name)


# ----------------------------------------------------------------------- judging
def judge_step(prompt, poses, blobs=None):
    """poses: one pose dict (or None) per photo, in the order they were taken. Pure: no camera, no Django.
    Returns (issues, delta). delta is how far the prompt's signal rose from the start of the burst to its peak."""
    issues, valid = [], [p for p in poses if p]
    if len(poses) < MIN_FRAMES:
        issues.append("too_few_frames")
    elif len(valid) < max(MIN_VALID, math.ceil(VALID_SHARE * len(poses))):
        issues.append("face_lost")
    if blobs and len({hashlib.sha256(b).hexdigest() for b in blobs}) < len(blobs):
        issues.append("duplicate_frames")
    delta = None
    if valid and prompt in METRIC and "too_few_frames" not in issues:
        series = [METRIC[prompt](p) for p in valid]
        start = sum(series[:2]) / len(series[:2])
        delta = round(max(series) - start, 3)
        if delta < MIN_DELTA[prompt]:
            issues.append("no_movement")
    return issues, delta


def evaluate(session, storage, engine):
    steps = []
    for frame in session.frames.order_by("step"):
        prompt = session.prompts[frame.step] if frame.step < len(session.prompts) else ""
        blobs = []
        for name in list(frame.burst or []) + [frame.path]:       # the main photo was taken last
            with storage.open(name, "rb") as fh:
                blobs.append(fh.read())
        poses = engine.poses(blobs)
        issues, delta = judge_step(prompt, poses, blobs)
        steps.append({"step": frame.step, "prompt": prompt, "photos": len(blobs),
                      "faces": sum(1 for p in poses if p), "delta": delta, "issues": issues,
                      "face_share": _median([p["face"] for p in poses if p]),
                      "sharp": _median([p["sharp"] for p in poses if p])})
    return {"steps": steps}


def _median(values):
    values = sorted(values)
    return round(values[len(values) // 2], 3) if values else None


def check(session, storage, engine):
    """None when the check may continue, or the message to show when it must fail."""
    current = mode()
    if current == "off":
        return None
    try:
        report = evaluate(session, storage, engine)
    except Exception:
        log.exception("Liveness check failed to run for session %s", session.pk)
        return DOWN if current == "enforce" else None
    bad = sorted({i for s in report["steps"] for i in s["issues"] if i in BLOCKING})
    if not report["steps"]:
        bad = ["too_few_frames"]
    log.info("liveness session=%s purpose=%s mode=%s blocked=%s steps=%s", session.pk, session.purpose, current, bad, report["steps"])
    return TEXT if bad and current == "enforce" else None
