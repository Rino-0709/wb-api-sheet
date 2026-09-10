"""
Fernet helpers — identical to telegramBot/utils/encryption.py.
Both services share the same FERNET_KEY from the environment.
"""

from cryptography.fernet import Fernet, InvalidToken
from loguru import logger

from config import settings

_fernet = Fernet(settings.fernet_key.get_secret_value().encode())


def encrypt_key(plaintext: str) -> str:
    token: bytes = _fernet.encrypt(plaintext.encode("utf-8"))
    return token.decode("utf-8")


def decrypt_key(ciphertext: str) -> str:
    try:
        plaintext: bytes = _fernet.decrypt(ciphertext.encode("utf-8"))
        return plaintext.decode("utf-8")
    except InvalidToken as exc:
        logger.error("Failed to decrypt WB API key — invalid Fernet token")
        raise ValueError("Cannot decrypt WB API key") from exc
