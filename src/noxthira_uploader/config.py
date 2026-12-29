from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_base_url: str = "http://localhost:8000"
    mcp_path_secret: str = Field(min_length=32)
    token_encryption_key: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/oauth/callback"
    database_path: Path = Path("./data/noxthira-uploader.sqlite3")
    upload_dir: Path = Path("./data/uploads")
    max_video_size_bytes: int = 25 * 1024 * 1024 * 1024
    max_thumbnail_size_bytes: int = 2 * 1024 * 1024
    upload_session_ttl_minutes: int = 120
    upload_chunk_size_bytes: int = 8 * 1024 * 1024

    @property
    def mcp_url(self) -> str:
        return f"{self.app_base_url.rstrip('/')}/mcp/{self.mcp_path_secret}"

    def validate_runtime(self) -> None:
        if len(self.mcp_path_secret) < 32:
            raise ValueError("MCP_PATH_SECRET must contain at least 32 characters.")
        if not self.app_base_url.startswith("https://") and "localhost" not in self.app_base_url:
            raise ValueError("APP_BASE_URL must use HTTPS outside local development.")
        if self.max_video_size_bytes <= 0 or self.max_video_size_bytes > 256 * 1024**3:
            raise ValueError("MAX_VIDEO_SIZE_BYTES must be between 1 byte and YouTube's 256 GiB limit.")
        if self.max_thumbnail_size_bytes <= 0:
            raise ValueError("MAX_THUMBNAIL_SIZE_BYTES must be positive.")
        if self.upload_session_ttl_minutes <= 0:
            raise ValueError("UPLOAD_SESSION_TTL_MINUTES must be positive.")
        if (
            self.upload_chunk_size_bytes < 256 * 1024
            or self.upload_chunk_size_bytes % (256 * 1024) != 0
        ):
            raise ValueError("UPLOAD_CHUNK_SIZE_BYTES must be a multiple of 256 KiB.")
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_runtime()
    return settings
