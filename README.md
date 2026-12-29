# Noxthira Uploader

**A real Claude Code plugin for publishing videos from Claude Code Web to YouTube.**

Noxthira Uploader is installed as a plugin in your Claude account. Its MCP server runs inside the Claude Code session, reads the generated video from the active workspace, and uploads it directly to YouTube through YouTube Data API v3.

**No Docker. No VPS. No public MCP server. No separate uploader deployment.**

## What it includes

- Installable Claude Code plugin with bundled MCP tools and skills.
- Direct video upload from the active Claude Code workspace.
- YouTube resumable upload in 8 MiB chunks.
- Persistent upload job state across plugin updates.
- Resume interrupted uploads when the YouTube resumable session is still valid.
- Private, unlisted, and public visibility.
- Optional scheduled publishing.
- Channel information and recent uploads.
- Update video title, description, tags, category, and visibility.
- Upload a JPEG or PNG thumbnail.
- Google OAuth credentials stored as sensitive plugin configuration values.
- No external npm packages or runtime dependency installation.

## Architecture

Claude Code Web session -> Noxthira Uploader plugin -> bundled local MCP process -> YouTube Data API v3.

The plugin's MCP process runs in the Claude Code session environment. The video file does not need to be copied to a separate server. The plugin reads only files inside the active workspace.

## Install in Claude Code Web

1. Open [Claude Customize](https://claude.ai/customize/plugins).
2. Open **Plugins** and choose **Add marketplace**.
3. Add the GitHub marketplace repository: `ItsMeMal/Noxthira-Uploader`.
4. Find **Noxthira Uploader** in that marketplace and add it to your account.
5. Start a **new Claude Code Web session** so the account plugin is loaded.

You can also upload a plugin ZIP directly. Download the `noxthira-uploader-plugin` artifact from the repository's latest successful GitHub Actions run, extract it, and upload the contents of `plugins/noxthira-uploader/` as a plugin.

Official docs: [Install plugins in cloud sessions](https://code.claude.com/docs/en/plugins/install) and [Create Claude Code plugins](https://code.claude.com/docs/en/plugins/create).

## One-time Google OAuth setup

The plugin connects to your own YouTube channel. You create OAuth credentials once; the plugin never asks you to deploy an OAuth server.

### 1. Create Google OAuth credentials

1. Open [Google Cloud Console](https://console.cloud.google.com/).
2. Create or select a project.
3. Enable **YouTube Data API v3**.
4. Configure Google Auth Platform and add your Google account as a test user during development.
5. Create an OAuth Client ID with application type **Desktop app**.
6. Download its JSON client-secret file to your own computer.

The plugin requests `youtube.force-ssl`. This is a broad YouTube scope that permits viewing and managing channel videos and related resources. Noxthira Uploader intentionally has no delete-video tool.

### 2. Generate a refresh token on your own computer

You need Node.js 20 or later on your own computer for this one-time step. Clone the repository, then run:

~~~bash
git clone https://github.com/ItsMeMal/Noxthira-Uploader.git
cd Noxthira-Uploader
node plugins/noxthira-uploader/scripts/google-oauth-setup.mjs /path/to/client_secret.json
~~~

Open the Google URL printed in the terminal and approve access. The helper uses a loopback callback on your own computer and PKCE; it does not run on a VPS or public server.

It prints three values:

- `GOOGLE_CLIENT_ID`
- `GOOGLE_CLIENT_SECRET`
- `GOOGLE_REFRESH_TOKEN`

Keep these values private. Do not paste them into chat, issues, commits, or screenshots.

### 3. Configure the plugin

In Claude, open **Customize -> Plugins -> Noxthira Uploader -> Configure** and enter the three values. All three fields are marked sensitive and are stored through Claude's plugin credential configuration, not in the repository.

Start a new Claude Code Web session, then call `youtube_connection_status`. The tool should return your channel name and ID.

**Google OAuth testing note:** refresh tokens issued to an external user while a Google OAuth consent screen is in Testing mode may expire after seven days for non-basic scopes. Move your OAuth app to Production and complete any verification Google requires before relying on long-lived publishing. See [Google OAuth 2.0](https://developers.google.com/identity/protocols/oauth2) and [OAuth app publishing status](https://support.google.com/cloud/answer/15549945).

## Publish a video

Ask Claude Code Web to publish the video. A typical flow is:

1. Generate the final video inside the current Claude Code workspace.
2. Ask Claude to call `youtube_upload_video` with the exact workspace file path and metadata.
3. The tool starts a resumable upload and returns a `job_id`.
4. Claude polls `youtube_upload_status` until the job is `complete` or `failed`.
5. The result includes the verified YouTube URL and video ID.

Default privacy is **private**. Claude must not set a video to public unless you explicitly request it.

For scheduled publication, supply a future ISO 8601 datetime with an explicit timezone, such as `2027-01-05T19:00:00+07:00`. YouTube scheduled videos remain private until the scheduled time.

## Available MCP tools

| Tool | Purpose |
| --- | --- |
| `youtube_connect` | Show one-time Google OAuth setup instructions |
| `youtube_connection_status` | Verify credentials and channel access |
| `youtube_channel_info` | Read channel details and statistics |
| `youtube_upload_video` | Start a resumable upload from the workspace |
| `youtube_upload_status` | Check progress and retrieve the verified video URL |
| `youtube_resume_upload` | Resume an interrupted upload session |
| `youtube_list_videos` | List recent channel uploads |
| `youtube_update_video` | Update metadata and visibility |
| `youtube_set_thumbnail` | Upload a JPEG or PNG thumbnail |

Skills are also included: `/noxthira-uploader:publish-video` and `/noxthira-uploader:manage-youtube`.

## Updates

When installed through the GitHub marketplace, update Noxthira Uploader from Claude's plugin manager. The marketplace tracks this repository, and each release updates the plugin's version in both `.claude-plugin/marketplace.json` and `plugins/noxthira-uploader/.claude-plugin/plugin.json`.

The plugin stores resumable job state under Claude's `CLAUDE_PLUGIN_DATA` directory, which is preserved across plugin updates. Do not remove the plugin's data directory if you need to keep an interrupted upload session.

## Development and validation

No packages need to be installed to run the plugin MCP server. It uses Node.js built-ins and the Claude Code MCP stdio protocol.

~~~bash
node --check plugins/noxthira-uploader/server/index.mjs
node --check plugins/noxthira-uploader/scripts/google-oauth-setup.mjs
node --test plugins/noxthira-uploader/tests/*.test.mjs
~~~

To verify the plugin in Claude Code locally, run:

~~~bash
claude plugin validate ./plugins/noxthira-uploader
~~~

## Security

- OAuth client ID, client secret, and refresh token are declared as sensitive plugin settings.
- The bundled MCP process never logs OAuth credentials or access tokens.
- Video paths are restricted to the active Claude Code workspace.
- Upload jobs and resumable session URLs are stored under Claude's plugin data directory with user-only file permissions where supported.
- Video uploads default to private.
- The plugin offers no delete-video operation.
- YouTube's `youtube.force-ssl` scope is broad. Only connect a channel you control, and remove the plugin's Google access from your Google Account settings if you no longer trust it.

## License

MIT
