---
name: manage-youtube
description: Inspect a YouTube channel, list recent uploads, update video metadata, or change a video's thumbnail and visibility.
---

# Manage YouTube

Use the Noxthira Uploader MCP tools.

- Call `youtube_connection_status` or `youtube_channel_info` before channel operations.
- Use `youtube_list_videos` to find a video and its video ID.
- Use `youtube_update_video` to change only the requested metadata fields.
- Use `youtube_set_thumbnail` to upload a JPEG or PNG from the current workspace.
- Verify changes from the returned API response.

Never delete videos. This plugin intentionally exposes no video-deletion tool.
