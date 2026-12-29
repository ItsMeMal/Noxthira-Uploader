---
name: publish-video
description: Create YouTube upload metadata, upload a video from the current Claude Code workspace, and verify the published result.
---

# Publish a YouTube video

Use the Noxthira Uploader MCP tools; do not use browser automation for video uploads.

1. Call `youtube_connection_status`. If not connected, run the `youtube_connect` setup instructions.
2. Confirm the finished video exists in the current workspace. Use its exact path and file size.
3. Ask the user for any missing publication choices. Never invent a title, factual description, audience classification, or publication date.
4. Call `youtube_upload_video` with the file path, title, description, tags, category, privacy status, and optional future publish time.
5. The tool returns an upload job ID. Poll `youtube_upload_status` until it reaches `complete` or `failed`.
6. Report the returned YouTube URL only after the server confirms a video ID.
7. The default visibility is PRIVATE. Do not switch a video to PUBLIC unless the user explicitly asks.

For scheduled publication, use an ISO 8601 timestamp with an explicit timezone. YouTube scheduled videos must remain private until the scheduled publication time.

The local MCP server reads files only from the active workspace. If a generated video is outside the workspace, copy it into the workspace first.
