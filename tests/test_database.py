from datetime import UTC, datetime, timedelta

from noxthira_uploader.database import Database


def test_oauth_state_is_single_use(tmp_path):
    database = Database(tmp_path / "state.sqlite3")
    database.add_oauth_state("state-hash")

    assert database.consume_oauth_state("state-hash") is True
    assert database.consume_oauth_state("state-hash") is False


def test_upload_session_round_trip(tmp_path):
    database = Database(tmp_path / "uploads.sqlite3")
    expiry = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
    database.create_upload_session(
        upload_id="upload-1",
        token_hash="token-hash",
        filename="video.mp4",
        mime_type="video/mp4",
        expected_size=1234,
        purpose="video",
        metadata={"title": "Test video", "tags": ["test"]},
        expires_at=expiry,
    )

    session = database.get_session_by_token("token-hash")
    assert session is not None
    assert session["upload_id"] == "upload-1"
    assert session["metadata"]["title"] == "Test video"

    database.update_upload_session(
        "upload-1",
        status="ready",
        file_path="/tmp/video.mp4",
        uploaded_size=1234,
        progress=1.0,
    )
    updated = database.get_upload_session("upload-1")
    assert updated["status"] == "ready"
    assert updated["progress"] == 1.0
    assert updated["file_path"] == "/tmp/video.mp4"


def test_expired_sessions_are_pruned(tmp_path):
    database = Database(tmp_path / "prune.sqlite3")
    expiry = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
    database.create_upload_session(
        upload_id="expired",
        token_hash="expired-token",
        filename="old.mp4",
        mime_type="video/mp4",
        expected_size=10,
        purpose="video",
        metadata={},
        expires_at=expiry,
    )
    database.update_upload_session("expired", file_path="/tmp/old.mp4")

    assert database.prune_expired_sessions() == ["/tmp/old.mp4"]
    assert database.get_upload_session("expired") is None
