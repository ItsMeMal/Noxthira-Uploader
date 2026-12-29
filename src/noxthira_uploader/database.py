import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso_now() -> str:
    return utc_now().isoformat()


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS oauth_credentials (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    encrypted_payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS oauth_states (
                    state_hash TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS upload_sessions (
                    upload_id TEXT PRIMARY KEY,
                    token_hash TEXT NOT NULL UNIQUE,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    expected_size INTEGER NOT NULL,
                    purpose TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    file_path TEXT,
                    uploaded_size INTEGER NOT NULL DEFAULT 0,
                    progress REAL NOT NULL DEFAULT 0,
                    video_id TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            connection.execute(
                "UPDATE upload_sessions SET status='interrupted', error='Server restarted during upload' "
                "WHERE status='uploading'"
            )

    def save_credentials(self, encrypted_payload: str) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO oauth_credentials(id, encrypted_payload, updated_at)
                VALUES(1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    encrypted_payload=excluded.encrypted_payload,
                    updated_at=excluded.updated_at
                """,
                (encrypted_payload, iso_now()),
            )

    def get_credentials(self) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT encrypted_payload FROM oauth_credentials WHERE id=1"
            ).fetchone()
        return str(row["encrypted_payload"]) if row else None

    def delete_credentials(self) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM oauth_credentials WHERE id=1")

    def add_oauth_state(self, state_hash: str) -> None:
        cutoff = (utc_now() - timedelta(minutes=15)).isoformat()
        with self.connect() as connection:
            connection.execute("DELETE FROM oauth_states WHERE created_at < ?", (cutoff,))
            connection.execute(
                "INSERT INTO oauth_states(state_hash, created_at) VALUES(?, ?)",
                (state_hash, iso_now()),
            )

    def consume_oauth_state(self, state_hash: str) -> bool:
        cutoff = (utc_now() - timedelta(minutes=15)).isoformat()
        with self.connect() as connection:
            row = connection.execute(
                "SELECT state_hash FROM oauth_states WHERE state_hash=? AND created_at>=?",
                (state_hash, cutoff),
            ).fetchone()
            if not row:
                return False
            connection.execute("DELETE FROM oauth_states WHERE state_hash=?", (state_hash,))
            return True

    def create_upload_session(
        self,
        *,
        upload_id: str,
        token_hash: str,
        filename: str,
        mime_type: str,
        expected_size: int,
        purpose: str,
        metadata: dict[str, Any],
        expires_at: str,
    ) -> None:
        now = iso_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO upload_sessions(
                    upload_id, token_hash, filename, mime_type, expected_size,
                    purpose, metadata_json, status, created_at, expires_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    upload_id,
                    token_hash,
                    filename,
                    mime_type,
                    expected_size,
                    purpose,
                    json.dumps(metadata),
                    now,
                    expires_at,
                    now,
                ),
            )

    @staticmethod
    def _session(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        result["metadata"] = json.loads(result.pop("metadata_json"))
        return result

    def get_upload_session(self, upload_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM upload_sessions WHERE upload_id=?", (upload_id,)
            ).fetchone()
        return self._session(row)

    def get_session_by_token(self, token_hash: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM upload_sessions WHERE token_hash=?", (token_hash,)
            ).fetchone()
        return self._session(row)

    def update_upload_session(self, upload_id: str, **fields: Any) -> None:
        allowed = {
            "status",
            "file_path",
            "uploaded_size",
            "progress",
            "video_id",
            "error",
            "updated_at",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        updates.setdefault("updated_at", iso_now())
        assignments = ", ".join(f"{key}=?" for key in updates)
        with self.connect() as connection:
            connection.execute(
                f"UPDATE upload_sessions SET {assignments} WHERE upload_id=?",
                (*updates.values(), upload_id),
            )

    def list_recent_sessions(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM upload_sessions ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 50)),),
            ).fetchall()
        return [self._session(row) for row in rows if row is not None]

    def prune_expired_sessions(self) -> list[str]:
        now = iso_now()
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT file_path FROM upload_sessions WHERE expires_at < ? "
                "AND status NOT IN ('uploading')",
                (now,),
            ).fetchall()
            connection.execute(
                "DELETE FROM upload_sessions WHERE expires_at < ? AND status NOT IN ('uploading')",
                (now,),
            )
        return [str(row["file_path"]) for row in rows if row["file_path"]]
