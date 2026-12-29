from cryptography.fernet import Fernet

from noxthira_uploader.config import Settings
from noxthira_uploader.security import decrypt_text, encrypt_text, hash_secret


def test_encryption_round_trip():
    settings = Settings(
        mcp_path_secret="x" * 40,
        token_encryption_key=Fernet.generate_key().decode("ascii"),
    )
    encrypted = encrypt_text("sensitive-token", settings)

    assert encrypted != "sensitive-token"
    assert decrypt_text(encrypted, settings) == "sensitive-token"


def test_secret_hash_is_deterministic():
    assert hash_secret("upload-token") == hash_secret("upload-token")
    assert hash_secret("upload-token") != hash_secret("another-token")
