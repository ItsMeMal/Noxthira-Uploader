import json
import secrets
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from .config import Settings
from .database import Database
from .security import decrypt_text, encrypt_text, hash_secret


YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]


class YouTubeOAuth:
    def __init__(self, settings: Settings, database: Database):
        self.settings = settings
        self.database = database

    def _client_config(self) -> dict[str, Any]:
        if not self.settings.google_client_id or not self.settings.google_client_secret:
            raise RuntimeError("Configure GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET first.")
        return {
            "web": {
                "client_id": self.settings.google_client_id,
                "client_secret": self.settings.google_client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [self.settings.google_redirect_uri],
            }
        }

    def _flow(self, state: str | None = None) -> Flow:
        flow = Flow.from_client_config(
            self._client_config(),
            scopes=YOUTUBE_SCOPES,
            state=state,
        )
        flow.redirect_uri = self.settings.google_redirect_uri
        return flow

    def begin(self) -> str:
        state = secrets.token_urlsafe(32)
        self.database.add_oauth_state(hash_secret(state))
        flow = self._flow(state)
        url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
        return url

    def complete(self, state: str, code: str) -> dict[str, Any]:
        if not state or not self.database.consume_oauth_state(hash_secret(state)):
            raise ValueError("OAuth state is invalid or expired. Start the connection again.")
        if not code:
            raise ValueError("Google did not return an authorization code.")
        flow = self._flow(state)
        flow.fetch_token(code=code)
        credentials = flow.credentials
        if not credentials.refresh_token:
            raise RuntimeError(
                "Google did not return a refresh token. Revoke this app in Google Account permissions "
                "and reconnect with consent."
            )
        self._store(credentials)
        return {"connected": True, "scopes": YOUTUBE_SCOPES}

    def _store(self, credentials: Credentials) -> None:
        encrypted = encrypt_text(credentials.to_json(), self.settings)
        self.database.save_credentials(encrypted)

    def credentials(self) -> Credentials:
        encrypted = self.database.get_credentials()
        if not encrypted:
            raise RuntimeError("YouTube is not connected. Call youtube_connect first.")
        data = json.loads(decrypt_text(encrypted, self.settings))
        credentials = Credentials.from_authorized_user_info(data, scopes=YOUTUBE_SCOPES)
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
            self._store(credentials)
        if not credentials.valid:
            raise RuntimeError("YouTube credentials are invalid. Reconnect the channel.")
        return credentials

    def disconnect(self) -> None:
        self.database.delete_credentials()

    def status(self) -> dict[str, Any]:
        connected = self.database.get_credentials() is not None
        return {
            "connected": connected,
            "connect_url": f"{self.settings.app_base_url.rstrip('/')}/oauth/start" if not connected else None,
        }

    def start_url(self) -> str:
        return self.begin()
