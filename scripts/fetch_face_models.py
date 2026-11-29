"""Download the face models at build time. Run from build.sh:  python scripts/fetch_face_models.py

Models are saved in FACE_MODEL_DIR (default: <repo>/models). Files that already exist are kept.
Exits with a non-zero status if any download fails, so a deploy never goes out without its models.
"""
import os
import sys
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = Path(os.environ.get("FACE_MODEL_DIR") or BASE_DIR / "models")

# file name -> (url, smallest plausible size in bytes)
# These names are the ones face_auth/engine.py loads (its MODELS tuple). Keep them in step.
MODELS = {
    # MediaPipe: landmarks and blendshapes (smile, blink, mouth open, head turn)
    "face_landmarker.task": (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
        1_000_000),
    # OpenCV YuNet: face detector
    "yunet.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        100_000),
    # OpenCV SFace: face matching
    "sface.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        1_000_000),
}


def fetch(name, url, min_size):
    target = MODEL_DIR / name
    if target.exists() and target.stat().st_size >= min_size:
        print(f"ok      {name} (already there)")
        return True
    tmp = target.with_suffix(target.suffix + ".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "klosa-build"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        if tmp.stat().st_size < min_size:
            raise ValueError(f"file is only {tmp.stat().st_size} bytes")
        tmp.replace(target)                         # only a complete file ever gets the real name
        print(f"fetched {name} ({target.stat().st_size:,} bytes)")
        return True
    except Exception as e:
        print(f"FAILED  {name}: {e}", file=sys.stderr)
        tmp.unlink(missing_ok=True)
        return False


def main():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(f"model folder: {MODEL_DIR}")
    results = [fetch(n, u, s) for n, (u, s) in MODELS.items()]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
