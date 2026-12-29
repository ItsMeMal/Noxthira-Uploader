import hashlib
import secrets

from cryptography.fernet import Fernet, InvalidToken

from .config import Settings


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def create_secret(length: int = 48) -> str:
    return secrets.token_urlsafe(length)


def encrypt_text(value: str, settings: Settings) -> str:
    if not settings.token_encryption_key:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is required before connecting a YouTube account.")
    try:
        cipher = Fernet(settings.token_encryption_key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is not a valid Fernet key.") from exc
    return cipher.encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_text(value: str, settings: Settings) -> str:
    if not settings.token_encryption_key:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is not configured.")
    try:
        cipher = Fernet(settings.token_encryption_key.encode("ascii"))
        return cipher.decrypt(value.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeEncodeError, InvalidToken) as exc:
        raise RuntimeError("Unable to decrypt stored YouTube credentials. Check TOKEN_ENCRYPTION_KEY.") from exc
