import asyncio
import os
import re
import shlex
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import anyio
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from .config import get_settings
from .database import Database
from .oauth import YouTubeOAuth
from .security import create_secret, hash_secret
from .youtube import YouTubeService, normalize_publish_at


settings = get_settings()
database = Database(settings.database_path)
oauth = YouTubeOAuth(settings, database)
mcp = MCPServer("Noxthira Uploader")
upload_tasks: dict[str, asyncio.Task[None]] = {}


def _youtube() -> YouTubeService:
    return YouTubeService(oauth, settings)


def _safe_filename(filename: str) -> str:
    clean = Path(filename.replace("\\", "/")).name.strip()
    if not clean or clean in {".", ".."}:
        raise ValueError("A valid filename is required.")
    return clean[:180]


def _upload_url(token: str) -> str:
    return f"{settings.app_base_url.rstrip('/')}/upload/{token}"


def _session_expiry() -> str:
    return (datetime.now(UTC) + timedelta(minutes=settings.upload_session_ttl_minutes)).isoformat()


def _new_upload_session(
    *,
    filename: str,
    mime_type: str,
    size_bytes: int,
    purpose: Literal["video", "thumbnail"],
    metadata: dict[str, Any],
) -> dict[str, Any]:
    filename = _safe_filename(filename)
    if size_bytes <= 0:
        raise ValueError("size_bytes must be greater than zero.")
    limit = settings.max_video_size_bytes if purpose == "video" else settings.max_thumbnail_size_bytes
    if size_bytes > limit:
        raise ValueError(f"File exceeds the configured {purpose} limit of {limit} bytes.")
    if purpose == "video" and not mime_type.startswith("video/"):
        raise ValueError("Video uploads must use a video/* MIME type.")
    if purpose == "thumbnail" and mime_type not in {"image/jpeg", "image/png"}:
        raise ValueError("Thumbnails must be JPEG or PNG images.")

    for expired_path in database.prune_expired_sessions():
        Path(expired_path).unlink(missing_ok=True)

    upload_id = str(uuid.uuid4())
    token = create_secret(32)
    database.create_upload_session(
        upload_id=upload_id,
        token_hash=hash_secret(token),
        filename=filename,
        mime_type=mime_type,
        expected_size=size_bytes,
        purpose=purpose,
        metadata=metadata,
        expires_at=_session_expiry(),
    )
    upload_url = _upload_url(token)
    helper_url = (
        "https://raw.githubusercontent.com/ItsMeMal/Noxthira-Uploader/main/"
        "scripts/transfer_file.py"
    )
    command = (
        f"curl -fsSL {shlex.quote(helper_url)} -o /tmp/noxthira-transfer.py && "
        f"python3 /tmp/noxthira-transfer.py --url {shlex.quote(upload_url)} "
        f"--file {shlex.quote(filename)} --content-type {shlex.quote(mime_type)}"
    )
    return {
        "upload_id": upload_id,
        "upload_url": upload_url,
        "method": "PUT",
        "expires_in_minutes": settings.upload_session_ttl_minutes,
        "expected_size_bytes": size_bytes,
        "transfer_helper_url": helper_url,
        "transfer_command": command,
        "resume_supported": True,
    }


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "service": "noxthira-uploader", "version": "0.1.0"})


@mcp.custom_route("/oauth/start", methods=["GET"])
async def oauth_start(_: Request):
    try:
        return JSONResponse({"authorization_url": oauth.start_url()})
    except Exception:
        return JSONResponse(
            {"error": "OAuth is not configured. Set the Google OAuth environment variables."},
            status_code=503,
        )


@mcp.custom_route("/oauth/callback", methods=["GET"])
async def oauth_callback(request: Request) -> HTMLResponse:
    if request.query_params.get("error"):
        return HTMLResponse(
            "<h1>YouTube connection was cancelled</h1><p>You can close this tab and retry from Claude.</p>",
            status_code=400,
        )
    state = request.query_params.get("state", "")
    code = request.query_params.get("code", "")
    try:
        oauth.complete(state, code)
    except Exception:
        return HTMLResponse(
            "<h1>YouTube connection failed</h1><p>Return to Claude and call youtube_connect to retry.</p>",
            status_code=400,
        )
    return HTMLResponse(
        "<h1>YouTube connected</h1><p>Your channel is connected to Noxthira Uploader. "
        "Return to Claude Code and continue.</p>",
        status_code=200,
    )


@mcp.custom_route("/upload/{token}", methods=["GET", "PUT"])
async def receive_upload(request: Request) -> JSONResponse:
    token = request.path_params["token"]
    session = database.get_session_by_token(hash_secret(token))
    if not session:
        return JSONResponse({"error": "Upload URL is invalid or expired."}, status_code=404)

    if request.method == "GET":
        if datetime.fromisoformat(session["expires_at"]) < datetime.now(UTC):
            return JSONResponse({"error": "Upload URL has expired."}, status_code=410)
        return JSONResponse(
            {
                "upload_id": session["upload_id"],
                "status": session["status"],
                "received_bytes": session["uploaded_size"],
                "expected_bytes": session["expected_size"],
                "progress": session["progress"],
            }
        )

    if session["status"] != "pending":
        return JSONResponse({"error": "This upload session is not accepting data."}, status_code=409)
    if datetime.fromisoformat(session["expires_at"]) < datetime.now(UTC):
        return JSONResponse({"error": "Upload URL has expired. Create a new upload session."}, status_code=410)

    request_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if request_type != session["mime_type"].lower():
        return JSONResponse({"error": "Content-Type does not match the upload session."}, status_code=415)

    expected_total = int(session["expected_size"])
    range_header = request.headers.get("content-range")
    if range_header:
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", range_header.strip())
        if not match:
            return JSONResponse(
                {"error": "Content-Range must use: bytes START-END/TOTAL."},
                status_code=400,
            )
        start, end, total = (int(value) for value in match.groups())
        if total != expected_total or start > end or end >= total:
            return JSONResponse({"error": "Content-Range does not match this upload session."}, status_code=400)
    else:
        start, end, total = 0, expected_total - 1, expected_total

    current_offset = int(session["uploaded_size"])
    if start != current_offset:
        return JSONResponse(
            {
                "error": "Chunk offset mismatch. Query the upload URL to get the current offset.",
                "received_bytes": current_offset,
            },
            status_code=409,
        )

    chunk_size = end - start + 1
    try:
        content_length = int(request.headers.get("content-length", "0"))
    except ValueError:
        content_length = 0
    if content_length and content_length != chunk_size:
        return JSONResponse({"error": "Content-Length does not match Content-Range."}, status_code=400)

    target = settings.upload_dir / f"{session['upload_id']}{Path(session['filename']).suffix}"
    partial = target.with_suffix(target.suffix + ".part")
    if start > 0 and not partial.exists():
        return JSONResponse({"error": "Partial upload data is missing. Create a new session."}, status_code=409)

    received = 0
    try:
        mode = "r+b" if partial.exists() else "wb"
        async with await anyio.open_file(partial, mode) as output:
            await output.seek(start)
            async for chunk in request.stream():
                received += len(chunk)
                if received > chunk_size:
                    raise ValueError("Chunk exceeds its declared Content-Range.")
                await output.write(chunk)
            if received != chunk_size:
                await output.truncate(start)
                raise ValueError(f"Incomplete chunk: received {received} of {chunk_size} bytes.")

        new_offset = end + 1
        if new_offset == expected_total:
            os.replace(partial, target)
            database.update_upload_session(
                session["upload_id"],
                status="ready",
                file_path=str(target),
                uploaded_size=new_offset,
                progress=1.0,
                error=None,
            )
            status = "ready"
        else:
            database.update_upload_session(
                session["upload_id"],
                file_path=str(partial),
                uploaded_size=new_offset,
                progress=new_offset / expected_total,
                error=None,
            )
            status = "receiving"
        return JSONResponse(
            {
                "upload_id": session["upload_id"],
                "status": status,
                "received_bytes": new_offset,
                "expected_bytes": expected_total,
                "progress": new_offset / expected_total,
            }
        )
    except Exception as exc:
        if partial.exists():
            async with await anyio.open_file(partial, "r+b") as output:
                await output.truncate(start)
            if start == 0:
                partial.unlink(missing_ok=True)
        return JSONResponse({"error": str(exc)}, status_code=400)


async def _run_video_upload(upload_id: str) -> None:
    session = database.get_upload_session(upload_id)
    if not session or session["status"] not in {"ready", "failed", "interrupted"}:
        return
    database.update_upload_session(upload_id, status="uploading", error=None, progress=0.0)
    try:
        def progress_callback(progress: float) -> None:
            database.update_upload_session(upload_id, progress=max(0.0, min(progress, 1.0)))

        result = await asyncio.to_thread(
            _youtube().upload_video,
            file_path=session["file_path"],
            metadata={**session["metadata"], "mime_type": session["mime_type"]},
            on_progress=progress_callback,
        )
        database.update_upload_session(
            upload_id,
            status="complete",
            video_id=result["video_id"],
            progress=1.0,
        )
        Path(session["file_path"]).unlink(missing_ok=True)
    except Exception as exc:
        database.update_upload_session(upload_id, status="failed", error=str(exc)[:1000])


def _start_task(upload_id: str) -> None:
    existing = upload_tasks.get(upload_id)
    if existing and not existing.done():
        return
    task = asyncio.create_task(_run_video_upload(upload_id))
    upload_tasks[upload_id] = task
    task.add_done_callback(lambda _: upload_tasks.pop(upload_id, None))


@mcp.tool()
async def youtube_connect() -> dict[str, Any]:
    """Connect a YouTube channel using Google's OAuth consent screen."""
    try:
        return {
            "connected": False,
            "authorization_url": oauth.start_url(),
            "instructions": "Open the authorization URL, select the YouTube channel, approve access, then return here.",
        }
    except Exception as exc:
        return {"connected": False, "error": str(exc)}


@mcp.tool()
async def youtube_connection_status() -> dict[str, Any]:
    """Check whether a YouTube channel is connected to this Noxthira Uploader instance."""
    result = oauth.status()
    if result["connected"]:
        try:
            result["channel"] = await asyncio.to_thread(_youtube().channel_info)
        except Exception as exc:
            result["channel_error"] = str(exc)
    return result


@mcp.tool()
async def youtube_channel_info() -> dict[str, Any]:
    """Get the connected YouTube channel's ID, name, subscriber count and video count."""
    try:
        return await asyncio.to_thread(_youtube().channel_info)
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
async def youtube_create_upload_session(
    filename: str,
    mime_type: str,
    size_bytes: int,
    title: str,
    description: str = "",
    tags: list[str] | None = None,
    category_id: str = "22",
    privacy_status: Literal["private", "unlisted", "public"] = "private",
    made_for_kids: bool | None = None,
    notify_subscribers: bool = False,
    publish_at: str | None = None,
) -> dict[str, Any]:
    """Create a one-time upload URL for a video produced in the Claude Code workspace.

    Transfer the local file with the returned transfer_command. It uses Content-Range chunks
    and can resume after an interrupted connection. Then call youtube_start_upload.
    publish_at is an optional future ISO 8601 datetime with timezone; scheduled videos remain private.
    """
    if not title.strip() or len(title) > 100:
        return {"error": "title must contain 1-100 characters."}
    if len(description) > 5000:
        return {"error": "description cannot exceed 5,000 characters."}
    if len(tags or []) > 500:
        return {"error": "YouTube accepts at most 500 tag entries."}
    try:
        scheduled = normalize_publish_at(publish_at)
        if scheduled and privacy_status != "private":
            return {"error": "Scheduled publication requires privacy_status='private'."}
        metadata = {
            "title": title.strip(),
            "description": description,
            "tags": tags or [],
            "category_id": category_id,
            "privacy_status": privacy_status,
            "made_for_kids": made_for_kids,
            "notify_subscribers": notify_subscribers,
            "publish_at": scheduled,
        }
        return _new_upload_session(
            filename=filename,
            mime_type=mime_type,
            size_bytes=size_bytes,
            purpose="video",
            metadata=metadata,
        )
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
async def youtube_start_upload(upload_id: str) -> dict[str, Any]:
    """Start a resumable YouTube upload for a video that has been transferred to its upload URL."""
    session = database.get_upload_session(upload_id)
    if not session:
        return {"error": "Upload session was not found."}
    if session["purpose"] != "video":
        return {"error": "This upload session is not a video."}
    if session["status"] not in {"ready", "failed", "interrupted"}:
        return {"error": f"Upload session is {session['status']}, not ready to upload."}
    if not session.get("file_path") or not Path(session["file_path"]).is_file():
        return {"error": "Video file is missing. Create a new upload session and transfer it again."}
    if not oauth.status()["connected"]:
        return {"error": "YouTube is not connected. Call youtube_connect first."}
    _start_task(upload_id)
    return {"upload_id": upload_id, "status": "uploading", "message": "Upload job started."}


@mcp.tool()
async def youtube_upload_status(upload_id: str) -> dict[str, Any]:
    """Get upload progress, failure reason, or the final YouTube video URL."""
    session = database.get_upload_session(upload_id)
    if not session:
        return {"error": "Upload session was not found."}
    result = {
        "upload_id": upload_id,
        "status": session["status"],
        "progress": session["progress"],
        "uploaded_bytes": session["uploaded_size"],
        "expected_bytes": session["expected_size"],
    }
    if session.get("video_id"):
        result["video_id"] = session["video_id"]
        result["url"] = f"https://www.youtube.com/watch?v={session['video_id']}"
    if session.get("error"):
        result["error"] = session["error"]
    return result


@mcp.tool()
async def youtube_list_videos(max_results: int = 10, page_token: str | None = None) -> dict[str, Any]:
    """List recent videos from the connected channel's uploads playlist."""
    try:
        return await asyncio.to_thread(_youtube().list_videos, max_results, page_token)
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
async def youtube_update_video(
    video_id: str,
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    category_id: str | None = None,
    privacy_status: Literal["private", "unlisted", "public"] | None = None,
) -> dict[str, Any]:
    """Update an existing channel video's title, description, tags, category, or visibility."""
    try:
        return await asyncio.to_thread(
            _youtube().update_video,
            video_id,
            title=title,
            description=description,
            tags=tags,
            category_id=category_id,
            privacy_status=privacy_status,
        )
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
async def youtube_create_thumbnail_session(
    filename: str,
    mime_type: Literal["image/jpeg", "image/png"],
    size_bytes: int,
    video_id: str,
) -> dict[str, Any]:
    """Create a one-time upload URL for a JPEG or PNG thumbnail for an existing video."""
    try:
        return _new_upload_session(
            filename=filename,
            mime_type=mime_type,
            size_bytes=size_bytes,
            purpose="thumbnail",
            metadata={"video_id": video_id},
        )
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
async def youtube_set_thumbnail(upload_id: str) -> dict[str, Any]:
    """Apply a previously transferred thumbnail image to the video in its upload session."""
    session = database.get_upload_session(upload_id)
    if not session or session["purpose"] != "thumbnail":
        return {"error": "Thumbnail upload session was not found."}
    if session["status"] != "ready" or not session.get("file_path"):
        return {"error": "Thumbnail file has not been transferred yet."}
    try:
        result = await asyncio.to_thread(
            _youtube().set_thumbnail,
            session["metadata"]["video_id"],
            session["file_path"],
            session["mime_type"],
        )
        database.update_upload_session(upload_id, status="complete")
        Path(session["file_path"]).unlink(missing_ok=True)
        return result
    except Exception as exc:
        database.update_upload_session(upload_id, status="failed", error=str(exc)[:1000])
        return {"error": str(exc)}


@mcp.tool()
async def youtube_disconnect() -> dict[str, Any]:
    """Remove the encrypted YouTube OAuth credentials stored by this Noxthira Uploader instance."""
    oauth.disconnect()
    return {
        "connected": False,
        "message": "Local credentials removed. To revoke Google account access completely, also remove Noxthira Uploader from your Google Account security settings.",
    }


@mcp.tool()
async def youtube_recent_upload_sessions(limit: int = 10) -> dict[str, Any]:
    """List recent video and thumbnail transfer sessions for this uploader instance."""
    items = database.list_recent_sessions(limit)
    return {
        "items": [
            {
                "upload_id": item["upload_id"],
                "filename": item["filename"],
                "purpose": item["purpose"],
                "status": item["status"],
                "progress": item["progress"],
                "created_at": item["created_at"],
                "expires_at": item["expires_at"],
                "video_id": item.get("video_id"),
            }
            for item in items
        ]
    }


def main() -> None:
    parsed_url = urlsplit(settings.app_base_url)
    hostname = parsed_url.hostname or "localhost"
    security = TransportSecuritySettings(
        allowed_hosts=[hostname, f"{hostname}:*"],
        allowed_origins=[settings.app_base_url.rstrip("/")],
    )
    mcp.run(
        transport="streamable-http",
        host="0.0.0.0",
        port=8000,
        streamable_http_path=f"/mcp/{settings.mcp_path_secret}",
        json_response=True,
        stateless_http=True,
        max_request_body_size=settings.upload_chunk_size_bytes + 1024 * 1024,
        transport_security=security,
    )


if __name__ == "__main__":
    main()
