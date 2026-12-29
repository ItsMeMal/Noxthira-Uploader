from datetime import UTC, datetime
from pathlib import Path
from collections.abc import Callable
from typing import Any

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from .config import Settings
from .oauth import YouTubeOAuth


class YouTubeService:
    def __init__(self, oauth: YouTubeOAuth, settings: Settings):
        self.oauth = oauth
        self.settings = settings

    def _client(self):
        return build("youtube", "v3", credentials=self.oauth.credentials(), cache_discovery=False)

    def channel_info(self) -> dict[str, Any]:
        response = self._client().channels().list(
            part="id,snippet,statistics,contentDetails",
            mine=True,
            maxResults=1,
        ).execute()
        items = response.get("items", [])
        if not items:
            raise RuntimeError("The connected Google account has no accessible YouTube channel.")
        channel = items[0]
        return {
            "channel_id": channel["id"],
            "title": channel.get("snippet", {}).get("title"),
            "description": channel.get("snippet", {}).get("description"),
            "custom_url": channel.get("snippet", {}).get("customUrl"),
            "subscriber_count": channel.get("statistics", {}).get("subscriberCount"),
            "video_count": channel.get("statistics", {}).get("videoCount"),
            "uploads_playlist_id": channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads"),
        }

    def upload_video(
        self,
        *,
        file_path: str,
        metadata: dict[str, Any],
        on_progress: Callable[[float], None] | None = None,
    ) -> dict[str, Any]:
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError("Uploaded video file is missing on the server.")
        snippet: dict[str, Any] = {
            "title": metadata["title"],
            "description": metadata.get("description", ""),
            "categoryId": metadata.get("category_id", "22"),
        }
        tags = metadata.get("tags") or []
        if tags:
            snippet["tags"] = tags
        status: dict[str, Any] = {
            "privacyStatus": metadata.get("privacy_status", "private"),
        }
        if metadata.get("made_for_kids") is not None:
            status["selfDeclaredMadeForKids"] = bool(metadata["made_for_kids"])
        publish_at = metadata.get("publish_at")
        if publish_at:
            status["privacyStatus"] = "private"
            status["publishAt"] = publish_at
        media = MediaFileUpload(
            str(path),
            mimetype=metadata["mime_type"],
            chunksize=self.settings.upload_chunk_size_bytes,
            resumable=True,
        )
        request = self._client().videos().insert(
            part="snippet,status",
            body={"snippet": snippet, "status": status},
            media_body=media,
            notifySubscribers=bool(metadata.get("notify_subscribers", False)),
        )
        response = None
        while response is None:
            progress, response = request.next_chunk(num_retries=5)
            if progress is not None and on_progress is not None:
                on_progress(float(progress.progress()))
        if not response or not response.get("id"):
            raise RuntimeError("YouTube did not return a video ID after upload.")
        video_id = response["id"]
        return {
            "video_id": video_id,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "title": response.get("snippet", {}).get("title", metadata["title"]),
            "privacy_status": response.get("status", {}).get("privacyStatus"),
            "upload_status": response.get("status", {}).get("uploadStatus"),
        }

    def list_videos(self, max_results: int = 10, page_token: str | None = None) -> dict[str, Any]:
        channel = self.channel_info()
        playlist_id = channel.get("uploads_playlist_id")
        if not playlist_id:
            return {"items": [], "next_page_token": None}
        playlist = self._client().playlistItems().list(
            part="snippet,contentDetails",
            playlistId=playlist_id,
            maxResults=max(1, min(max_results, 50)),
            pageToken=page_token,
        ).execute()
        video_ids = [
            item.get("contentDetails", {}).get("videoId")
            for item in playlist.get("items", [])
            if item.get("contentDetails", {}).get("videoId")
        ]
        videos = []
        if video_ids:
            details = self._client().videos().list(
                part="snippet,status,contentDetails,statistics",
                id=",".join(video_ids),
                maxResults=len(video_ids),
            ).execute()
            for item in details.get("items", []):
                videos.append(
                    {
                        "video_id": item["id"],
                        "title": item.get("snippet", {}).get("title"),
                        "description": item.get("snippet", {}).get("description"),
                        "published_at": item.get("snippet", {}).get("publishedAt"),
                        "privacy_status": item.get("status", {}).get("privacyStatus"),
                        "upload_status": item.get("status", {}).get("uploadStatus"),
                        "view_count": item.get("statistics", {}).get("viewCount"),
                        "url": f"https://www.youtube.com/watch?v={item['id']}",
                    }
                )
        return {"items": videos, "next_page_token": playlist.get("nextPageToken")}

    def update_video(
        self,
        video_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        tags: list[str] | None = None,
        category_id: str | None = None,
        privacy_status: str | None = None,
    ) -> dict[str, Any]:
        client = self._client()
        current = client.videos().list(part="snippet,status", id=video_id).execute().get("items", [])
        if not current:
            raise ValueError(f"Video {video_id} was not found or is not editable by this channel.")
        video = current[0]
        source_snippet = video.get("snippet", {})
        snippet = {
            key: source_snippet[key]
            for key in (
                "title",
                "description",
                "tags",
                "categoryId",
                "defaultLanguage",
                "defaultAudioLanguage",
            )
            if key in source_snippet
        }
        if title is not None:
            snippet["title"] = title
        if description is not None:
            snippet["description"] = description
        if tags is not None:
            snippet["tags"] = tags
        if category_id is not None:
            snippet["categoryId"] = category_id

        parts = []
        body: dict[str, Any] = {"id": video_id}
        if any(value is not None for value in (title, description, tags, category_id)):
            body["snippet"] = snippet
            parts.append("snippet")
        if privacy_status is not None:
            body["status"] = {"privacyStatus": privacy_status}
            parts.append("status")
        if not parts:
            raise ValueError("Provide at least one field to update.")
        updated = client.videos().update(part=",".join(parts), body=body).execute()
        return {
            "video_id": updated["id"],
            "title": updated.get("snippet", {}).get("title"),
            "privacy_status": updated.get("status", {}).get("privacyStatus"),
            "url": f"https://www.youtube.com/watch?v={updated['id']}",
        }

    def set_thumbnail(self, video_id: str, file_path: str, mime_type: str) -> dict[str, Any]:
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError("Thumbnail file is missing on the server.")
        response = self._client().thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(path), mimetype=mime_type, resumable=False),
        ).execute()
        thumbnails = response.get("items", [])
        return {
            "video_id": video_id,
            "thumbnail_url": thumbnails[0].get("url") if thumbnails else None,
            "updated": True,
        }


def normalize_publish_at(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("publish_at must be an ISO 8601 datetime.") from exc
    if parsed.tzinfo is None:
        raise ValueError("publish_at must include a timezone, such as Z or +07:00.")
    parsed = parsed.astimezone(UTC)
    if parsed <= datetime.now(UTC):
        raise ValueError("publish_at must be in the future.")
    return parsed.isoformat(timespec="seconds").replace("+00:00", "Z")
