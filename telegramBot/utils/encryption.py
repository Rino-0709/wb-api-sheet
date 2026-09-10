"""
Fernet symmetric encryption helpers for WB API keys.

Keys are stored encrypted in the database. The Fernet secret is loaded
from the FERNET_KEY environment variable.

Usage
-----
    encrypted = encrypt_key("eyJhbGci...")
    original  = decrypt_key(encrypted)
"""

from cryptography.fernet import Fernet, InvalidToken
from loguru import logger

from config import settings

_fernet = Fernet(settings.fernet_key.get_secret_value().encode())


def encrypt_key(plaintext: str) -> str:
    """Encrypt a plaintext WB API key and return a UTF-8 string token."""
    token: bytes = _fernet.encrypt(plaintext.encode("utf-8"))
    return token.decode("utf-8")


def decrypt_key(ciphertext: str) -> str:
    """
    Decrypt a previously encrypted WB API key.

    Raises
    ------
    ValueError
        If the token is invalid or was encrypted with a different key.
    """
    try:
        plaintext: bytes = _fernet.decrypt(ciphertext.encode("utf-8"))
        return plaintext.decode("utf-8")
    except InvalidToken as exc:
        logger.error("Failed to decrypt WB API key — invalid token")
        raise ValueError("Cannot decrypt WB API key") from exc
