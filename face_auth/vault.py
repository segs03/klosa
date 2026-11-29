import base64
import hashlib
import logging

from cryptography.fernet import Fernet
from django.conf import settings

log = logging.getLogger("face_auth")
_warned = False


def _fernet():
    global _warned
    key = getattr(settings, "FACE_AUTH_KEY", "")
    if key:
        return Fernet(key.encode())
    if not _warned and not settings.DEBUG:
        _warned = True
        log.warning("FACE_AUTH_KEY is not set: face templates are encrypted with a key derived from SECRET_KEY. "
                    "Changing SECRET_KEY would make every stored template unreadable. Set FACE_AUTH_KEY.")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("face:" + settings.SECRET_KEY).encode()).digest()))


def seal(raw):
    return _fernet().encrypt(raw)


def unseal(token):
    return _fernet().decrypt(bytes(token))