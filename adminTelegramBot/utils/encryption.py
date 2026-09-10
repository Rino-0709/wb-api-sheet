from __future__ import annotations

from cryptography.fernet import Fernet

from config import settings

_fernet = Fernet(settings.fernet_key.get_secret_value().encode())


def encrypt_key(plaintext: str) -> str:
    token = _fernet.encrypt(plaintext.encode("utf-8"))
    return token.decode("utf-8")
