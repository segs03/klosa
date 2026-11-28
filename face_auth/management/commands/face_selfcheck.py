from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand

from face_auth import engine, liveness, service, vault


class Command(BaseCommand):
    help = ("Check the face engine, its models, the encryption key and photo storage. "
            "Add --image photo.jpg to see what the engine reads from a real photo, "
            "and --image2 other.jpg to compare two photos.")

    def add_arguments(self, parser):
        parser.add_argument("--image")
        parser.add_argument("--image2")

    def line(self, ok, text):
        self.stdout.write(("OK    " if ok else "FAIL  ") + text)
        return ok

    def handle(self, *args, **opts):
        good = True
        for lib in ("cv2", "mediapipe", "numpy"):
            try:
                module = __import__(lib)
                good &= self.line(True, f"{lib} {getattr(module, '__version__', '')}")
            except ImportError:
                good &= self.line(False, f"{lib} is not installed")
        import os
        for name in engine.MODELS:
            path = os.path.join(settings.FACE_MODEL_DIR, name)
            size = os.path.getsize(path) // 1024 if os.path.isfile(path) else None
            good &= self.line(size is not None, f"model {name}: " + (f"{size} KB" if size else f"missing in {settings.FACE_MODEL_DIR}"))
        ready = engine.available()
        good &= self.line(ready, "engine.available()")
        if ready:
            try:
                engine._load()
                self.line(True, "models load")
            except Exception as error:
                good &= self.line(False, f"models did not load: {error}")
        try:
            good &= self.line(vault.unseal(vault.seal(b"x")) == b"x", "encryption key works")
        except Exception as error:
            good &= self.line(False, f"encryption key problem: {error}")
        try:
            name = service.storage.save("face/selfcheck.txt", ContentFile(b"ok"))
            service.storage.delete(name)
            good &= self.line(True, "photo storage can write and delete")
        except Exception as error:
            good &= self.line(False, f"photo storage problem: {error}")

        self.stdout.write(f"FACE_ENFORCE={sorted(settings.FACE_ENFORCE)}  auto threshold={settings.FACE_AUTO_THRESHOLD}  "
                          f"duplicate threshold={settings.FACE_DUPLICATE_THRESHOLD}  liveness mode={liveness.mode()}")

        if ready and opts["image"]:
            data = [open(p, "rb").read() for p in (opts["image"], opts["image2"]) if p]
            for path, pose in zip((opts["image"], opts["image2"]), engine.poses(data)):
                if pose is None:
                    self.line(False, f"{path}: no single clear face found")
                else:
                    shown = {k: round(v, 2) for k, v in pose.items()}
                    self.line(True, f"{path}: {shown}")
                    self.stdout.write("      what each prompt would see: " + ", ".join(
                        f"{k}={'yes' if rule(pose) else 'no'}" for k, rule in engine.RULES.items()))
            if opts["image2"]:
                a, b = engine.embed(data[0]), engine.embed(data[1])
                if a and b:
                    score = engine.similarity(a, b)
                    verdict = "same person" if score >= settings.FACE_AUTO_THRESHOLD else "different people"
                    self.line(True, f"similarity {score:.2f} -> {verdict} (login needs {settings.FACE_AUTO_THRESHOLD}, "
                                    f"duplicate flag at {settings.FACE_DUPLICATE_THRESHOLD})")
                else:
                    self.line(False, "could not read a face in one of the photos")
        self.stdout.write("All checks passed." if good else "Some checks failed. Fix the FAIL lines first.")
