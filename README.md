# Noxthira Uploader

Self-hosted YouTube publishing for Claude Code, exposed as a remote Model Context Protocol (MCP) server.

Noxthira Uploader lets Claude create video assets in a cloud workspace, transfer them to your own server, and publish them to the YouTube channel you authorize. It does not depend on a third-party social publishing platform.

## Features

- Remote MCP over Streamable HTTP.
- Google OAuth 2.0 with encrypted, persistent credentials.
- Resumable transfer from a Claude Code workspace to your server.
- Resumable upload from your server to YouTube.
- Private, unlisted, and public publishing.
- Scheduled publication using YouTube's publishAt field.
- Channel information and recent video listing.
- Video title, description, tag, category, and visibility updates.
- JPEG/PNG thumbnail transfer and publishing.
- Upload job status and progress tracking.
- Docker deployment with persistent storage and a health check.

## Architecture

Claude Code Web -> Noxthira Remote MCP -> temporary video storage -> YouTube Data API v3 -> your channel.

The MCP tool call does not carry a large MP4 payload. It creates a short-lived, single-use upload URL. Claude Code transfers the file from its cloud workspace to that URL, then starts the YouTube upload through MCP. The transfer endpoint accepts Content-Range chunks and can resume from the last confirmed byte offset.

## Requirements

- A Linux server or VPS reachable over public HTTPS.
- Docker Engine and Docker Compose.
- A domain name pointed at the server.
- A Google Cloud project with YouTube Data API v3 enabled.
- A Google OAuth 2.0 Web application client.
- Claude Code with access to custom connectors / remote MCP servers.

## 1. Configure Google OAuth

1. Open Google Cloud Console and create or select a project.
2. Enable **YouTube Data API v3**.
3. Configure the Google Auth Platform consent screen and add your Google account as a test user while developing.
4. Create an OAuth client ID with application type **Web application**.
5. Add this exact authorized redirect URI: https://YOUR_DOMAIN/oauth/callback.
6. Copy the client ID and client secret.

Noxthira requests the youtube.force-ssl scope because the feature set includes listing and updating videos and setting thumbnails, not just uploading. This is a powerful YouTube scope: it grants broad access to view, edit, and delete YouTube videos, ratings, comments, and captions. The application itself exposes no delete-video tool.

For a Google OAuth app left in **Testing**, Google says authorizations and refresh tokens for external test users expire after seven days when non-profile scopes are requested. Move the consent screen to Production and complete any verification Google requires before relying on long-lived unattended uploads. See Google's [OAuth refresh-token rules](https://developers.google.com/identity/protocols/oauth2) and [app audience guide](https://support.google.com/cloud/answer/15549945).

## 2. Deploy the service

Clone the repository on the server:

~~~bash
git clone https://github.com/ItsMeMal/Noxthira-Uploader.git
cd Noxthira-Uploader
cp .env.example .env
~~~

Generate the two secrets. The helper uses Python's standard library and prints values to paste into .env:

~~~bash
python3 scripts/generate_secrets.py
~~~

Set these values in .env:

- APP_BASE_URL: public HTTPS origin, for example https://uploader.example.com.
- MCP_PATH_SECRET: the generated long random path secret.
- TOKEN_ENCRYPTION_KEY: the generated Fernet key. Back it up securely. Losing it makes stored OAuth credentials unreadable.
- GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET: from Google Cloud.
- GOOGLE_REDIRECT_URI: exactly https://uploader.example.com/oauth/callback.

Then start the container:

~~~bash
docker compose up -d --build
docker compose logs -f
~~~

The service listens on 127.0.0.1:8000 on the host. Persistent database and video transfer files live in the noxthira_uploader_data Docker volume.

### Reverse proxy example (Caddy)

~~~text
uploader.example.com {
    reverse_proxy 127.0.0.1:8000
}
~~~

Point DNS at the server and allow inbound ports 80 and 443. Caddy provisions HTTPS automatically. Do not expose port 8000 directly to the public internet.

Check health:

~~~bash
curl https://uploader.example.com/healthz
~~~

## 3. Connect Claude Code Web

The MCP endpoint is:

~~~text
https://YOUR_DOMAIN/mcp/YOUR_MCP_PATH_SECRET
~~~

Add it as a custom connector in Claude at [Settings -> Connectors](https://claude.ai/customize/connectors). Use the exact HTTPS MCP endpoint above. This is a private, no-login connector whose unguessable path acts as its access credential; keep the URL secret and rotate MCP_PATH_SECRET if it leaks.

After connecting the account-level connector, start a new Claude Code Web session or reload the connectors. Claude Code sessions can use connectors configured in claude.ai. See the official [Claude Code MCP guide](https://code.claude.com/docs/en/mcp).

You can also register it from a terminal with a compatible Claude Code CLI:

~~~bash
claude mcp add --web noxthira-uploader https://YOUR_DOMAIN/mcp/YOUR_MCP_PATH_SECRET
~~~

Current Anthropic documentation requires Claude Code v2.1.330+ on Pro, Max, or Ultra for --web (v2.1.332+ on Team/Enterprise). The account-level connector is what makes it available to cloud sessions.

## 4. Connect your YouTube channel

In Claude Code, call youtube_connect. Open the returned Google authorization URL, choose the channel, and approve access. Google redirects to /oauth/callback. Then call youtube_connection_status to confirm the channel name and ID.

Credentials are encrypted in SQLite using TOKEN_ENCRYPTION_KEY. The database and uploaded files persist in the Docker volume.

## 5. Publish a video from Claude Code Web

A typical flow:

1. Generate the final MP4 inside the Claude Code cloud workspace.
2. Call youtube_create_upload_session with the file name, MIME type, exact file size, title, description, tags, category, and desired privacy status.
3. Transfer the file using the returned one-time upload_url. For a resumable transfer, make the helper available in the workspace and run:

~~~bash
curl -fsSL https://raw.githubusercontent.com/ItsMeMal/Noxthira-Uploader/main/scripts/transfer_file.py -o /tmp/noxthira-transfer.py
python3 /tmp/noxthira-transfer.py --url "UPLOAD_URL_FROM_MCP" --file "./final.mp4" --content-type "video/mp4"
~~~

4. Call youtube_start_upload with the returned upload_id.
5. Poll youtube_upload_status until it reports complete. Use the returned YouTube URL.

The helper checks the server's confirmed byte offset and retries failed chunks. The upload URL is single-use and expires after UPLOAD_SESSION_TTL_MINUTES.

For a scheduled video, supply publish_at as a future ISO 8601 datetime with an explicit timezone, for example 2027-01-05T19:00:00+07:00. YouTube requires scheduled videos to be private until publication.

## MCP tools

| Tool | Purpose |
| --- | --- |
| youtube_connect | Start Google OAuth connection |
| youtube_connection_status | Check channel connection |
| youtube_channel_info | Read channel information |
| youtube_create_upload_session | Create a one-time resumable video transfer URL |
| youtube_start_upload | Start the server-to-YouTube resumable upload |
| youtube_upload_status | Read transfer and YouTube upload status |
| youtube_list_videos | List recent channel uploads |
| youtube_update_video | Update video metadata and visibility |
| youtube_create_thumbnail_session | Create a thumbnail transfer URL |
| youtube_set_thumbnail | Apply an uploaded thumbnail |
| youtube_recent_upload_sessions | Inspect recent transfer jobs |
| youtube_disconnect | Remove locally stored OAuth credentials |

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| APP_BASE_URL | http://localhost:8000 | Public HTTPS service origin |
| MCP_PATH_SECRET | required | Secret path segment for the MCP endpoint |
| TOKEN_ENCRYPTION_KEY | required to connect | Fernet key used to encrypt OAuth credentials |
| GOOGLE_CLIENT_ID | empty | Google OAuth client ID |
| GOOGLE_CLIENT_SECRET | empty | Google OAuth client secret |
| GOOGLE_REDIRECT_URI | localhost callback | Exact registered OAuth callback |
| DATABASE_PATH | ./data/noxthira-uploader.sqlite3 | SQLite database path |
| UPLOAD_DIR | ./data/uploads | Temporary upload storage |
| MAX_VIDEO_SIZE_BYTES | 25 GiB | Maximum video transfer size |
| MAX_THUMBNAIL_SIZE_BYTES | 2 MiB | Maximum thumbnail transfer size |
| UPLOAD_SESSION_TTL_MINUTES | 120 | Lifetime of a one-time upload URL |
| UPLOAD_CHUNK_SIZE_BYTES | 8 MiB | YouTube resumable-upload chunk size; use a multiple of 256 KiB |

## Security notes

- Keep .env, the MCP endpoint URL, database volume, and backups private.
- The MCP path secret is a bearer credential embedded in the URL. Anyone who obtains it can use the tools on this instance.
- The upload URL token is random, single-use, size-limited, and expires automatically.
- Google OAuth tokens are encrypted at rest. Back up TOKEN_ENCRYPTION_KEY separately from the database.
- The server does not expose an arbitrary filesystem path tool.
- Video publication defaults to **private**. Set public or unlisted only when explicitly requested.
- Do not put credentials in GitHub, prompts, or generated logs.
- youtube_disconnect removes local credentials. To fully revoke consent, also remove the app from your Google Account security settings.

## Development

~~~bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
ruff check .
pytest
~~~

Run locally after configuring .env:

~~~bash
python -m noxthira_uploader
~~~

The MCP endpoint uses Streamable HTTP. The HTTP upload and OAuth callback endpoints share the same process.

## Updating

~~~bash
cd Noxthira-Uploader
git pull --ff-only
docker compose up -d --build
~~~

Back up the Docker volume before major upgrades. Never replace TOKEN_ENCRYPTION_KEY during an update unless you intentionally want to disconnect and re-authorize the channel.

## License

MIT
