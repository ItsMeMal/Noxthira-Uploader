import { createInterface } from "node:readline";
import { promises as fs } from "node:fs";
import path from "node:path";
import os from "node:os";
import { randomUUID } from "node:crypto";

const API = "https://www.googleapis.com";
const OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token";
const SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"];
const CHUNK_SIZE = 8 * 1024 * 1024;
const MAX_THUMBNAIL_SIZE = 2 * 1024 * 1024;
const MAX_VIDEO_SIZE = 256_000_000_000;

const env = process.env;
const workspaceRoot = path.resolve(env.CLAUDE_PROJECT_DIR || process.cwd());
const pluginData = path.resolve(env.CLAUDE_PLUGIN_DATA || path.join(os.homedir(), ".noxthira-uploader"));
const jobsFile = path.join(pluginData, "jobs.json");
const jobs = new Map();
let cachedAccessToken = null;
let cachedAccessTokenExpiry = 0;

async function persistJobs() {
  await fs.mkdir(pluginData, { recursive: true });
  const serializable = [...jobs.values()].map(({ task, ...job }) => job);
  const temporary = `${jobsFile}.tmp`;
  await fs.writeFile(temporary, JSON.stringify(serializable, null, 2), { mode: 0o600 });
  await fs.rename(temporary, jobsFile);
}

async function loadJobs() {
  try {
    const content = await fs.readFile(jobsFile, "utf8");
    for (const job of JSON.parse(content)) {
      if (job.status === "uploading") {
        job.status = "interrupted";
        job.message = "The Claude Code session ended while this upload was running. Resume it with youtube_resume_upload.";
      }
      jobs.set(job.job_id, job);
    }
  } catch (error) {
    if (error.code !== "ENOENT") {
      console.error("Could not load upload history:", error.message);
    }
  }
}

function requireCredentials() {
  const missing = ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"]
    .filter((key) => !env[key]);
  if (missing.length) {
    throw new Error(
      `YouTube is not configured. Open the Noxthira Uploader plugin settings and fill: ${missing.join(", ")}.`
    );
  }
}

async function accessToken(forceRefresh = false) {
  requireCredentials();
  if (!forceRefresh && cachedAccessToken && Date.now() < cachedAccessTokenExpiry - 60_000) {
    return cachedAccessToken;
  }
  const body = new URLSearchParams({
    client_id: env.GOOGLE_CLIENT_ID,
    client_secret: env.GOOGLE_CLIENT_SECRET,
    refresh_token: env.GOOGLE_REFRESH_TOKEN,
    grant_type: "refresh_token"
  });
  const response = await fetch(OAUTH_TOKEN_URL, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || !payload.access_token) {
    throw new Error(`Google OAuth refresh failed (${response.status}): ${payload.error_description || payload.error || "No access token returned"}`);
  }
  cachedAccessToken = payload.access_token;
  cachedAccessTokenExpiry = Date.now() + Number(payload.expires_in || 3600) * 1000;
  return cachedAccessToken;
}

async function apiRequest(url, options = {}, retryAuth = true) {
  const token = await accessToken();
  const headers = new Headers(options.headers || {});
  headers.set("authorization", `Bearer ${token}`);
  const response = await fetch(url, { ...options, headers });
  if (response.status === 401 && retryAuth) {
    await accessToken(true);
    return apiRequest(url, options, false);
  }
  const bodyText = await response.text();
  let data = {};
  try { data = bodyText ? JSON.parse(bodyText) : {}; } catch {}
  if (!response.ok) {
    const apiMessage = data?.error?.message || bodyText.slice(0, 500) || response.statusText;
    throw new Error(`YouTube API error ${response.status}: ${apiMessage}`);
  }
  return data;
}

function resultText(value) {
  return { content: [{ type: "text", text: JSON.stringify(value, null, 2) }] };
}

function failText(message) {
  return { isError: true, content: [{ type: "text", text: message }] };
}

function schema(properties = {}, required = []) {
  return { type: "object", properties, required, additionalProperties: false };
}

const tools = [
  {
    name: "youtube_connect",
    description: "Show the one-time Google OAuth setup steps for connecting a YouTube channel to this plugin.",
    inputSchema: schema()
  },
  {
    name: "youtube_connection_status",
    description: "Check whether YouTube OAuth credentials are configured and whether they can access a channel.",
    inputSchema: schema()
  },
  {
    name: "youtube_channel_info",
    description: "Read the connected YouTube channel name, ID, statistics, and uploads playlist.",
    inputSchema: schema()
  },
  {
    name: "youtube_upload_video",
    description: "Start a resumable upload for an MP4 or other video file in the active Claude Code workspace. The default privacy is private.",
    inputSchema: schema({
      file_path: { type: "string", description: "Path to the video file inside the active workspace." },
      title: { type: "string", minLength: 1, maxLength: 100 },
      description: { type: "string", maxLength: 5000 },
      tags: { type: "array", items: { type: "string", maxLength: 500 }, maxItems: 500 },
      category_id: { type: "string", default: "22" },
      privacy_status: { type: "string", enum: ["private", "unlisted", "public"], default: "private" },
      notify_subscribers: { type: "boolean", default: false },
      made_for_kids: { type: "boolean" },
      publish_at: { type: "string", description: "Optional future ISO 8601 timestamp with timezone, e.g. 2027-01-05T19:00:00+07:00." }
    }, ["file_path", "title"])
  },
  {
    name: "youtube_upload_status",
    description: "Get the current progress, result, YouTube video ID, or error for an upload job.",
    inputSchema: schema({ job_id: { type: "string" } }, ["job_id"])
  },
  {
    name: "youtube_resume_upload",
    description: "Resume an interrupted YouTube resumable upload using its persisted upload session.",
    inputSchema: schema({ job_id: { type: "string" } }, ["job_id"])
  },
  {
    name: "youtube_list_videos",
    description: "List recent videos from the connected channel's uploads playlist.",
    inputSchema: schema({
      max_results: { type: "integer", minimum: 1, maximum: 50, default: 10 },
      page_token: { type: "string" }
    })
  },
  {
    name: "youtube_update_video",
    description: "Update title, description, tags, category, or visibility for a video owned by the connected channel.",
    inputSchema: schema({
      video_id: { type: "string" },
      title: { type: "string", minLength: 1, maxLength: 100 },
      description: { type: "string", maxLength: 5000 },
      tags: { type: "array", items: { type: "string" }, maxItems: 500 },
      category_id: { type: "string" },
      privacy_status: { type: "string", enum: ["private", "unlisted", "public"] }
    }, ["video_id"])
  },
  {
    name: "youtube_set_thumbnail",
    description: "Set a JPEG or PNG thumbnail for a channel video using a file inside the active workspace.",
    inputSchema: schema({
      video_id: { type: "string" },
      file_path: { type: "string" }
    }, ["video_id", "file_path"])
  }
];

async function resolveWorkspaceFile(inputPath) {
  if (!inputPath || typeof inputPath !== "string") {
    throw new Error("file_path must be a non-empty path.");
  }
  const absolute = path.resolve(workspaceRoot, inputPath);
  const relative = path.relative(workspaceRoot, absolute);
  if (relative.startsWith("..") || path.isAbsolute(relative)) {
    throw new Error("File access is restricted to the active Claude Code workspace. Copy the video into the workspace first.");
  }
  const realPath = await fs.realpath(absolute);
  const realRelative = path.relative(workspaceRoot, realPath);
  if (realRelative.startsWith("..") || path.isAbsolute(realRelative)) {
    throw new Error("The resolved file is outside the active workspace.");
  }
  const stat = await fs.stat(realPath);
  if (!stat.isFile()) throw new Error("The selected path is not a file.");
  return { filePath: realPath, size: stat.size };
}

function validatePublishAt(value) {
  if (!value) return undefined;
  const date = new Date(value);
  if (Number.isNaN(date.getTime()) || !/(Z|[+-]\d\d:\d\d)$/i.test(value)) {
    throw new Error("publish_at must be a valid ISO 8601 timestamp with an explicit timezone.");
  }
  if (date.getTime() <= Date.now()) throw new Error("publish_at must be in the future.");
  return date.toISOString();
}

function youtubeVideoUrl(videoId) {
  return `https://www.youtube.com/watch?v=${videoId}`;
}

function videoMimeType(filePath) {
  const types = {
    ".mp4": "video/mp4",
    ".m4v": "video/x-m4v",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".mpeg": "video/mpeg",
    ".mpg": "video/mpeg",
    ".3gp": "video/3gpp",
    ".wmv": "video/x-ms-wmv",
    ".flv": "video/x-flv",
    ".mkv": "video/x-matroska"
  };
  return types[path.extname(filePath).toLowerCase()] || null;
}

async function createUploadSession(job) {
  const params = new URLSearchParams({
    uploadType: "resumable",
    part: "snippet,status",
    notifySubscribers: String(Boolean(job.metadata.notify_subscribers))
  });
  const body = {
    snippet: {
      title: job.metadata.title,
      description: job.metadata.description || "",
      categoryId: job.metadata.category_id || "22"
    },
    status: {
      privacyStatus: job.metadata.publish_at ? "private" : (job.metadata.privacy_status || "private")
    }
  };
  if (job.metadata.tags?.length) body.snippet.tags = job.metadata.tags;
  if (typeof job.metadata.made_for_kids === "boolean") {
    body.status.selfDeclaredMadeForKids = job.metadata.made_for_kids;
  }
  if (job.metadata.publish_at) body.status.publishAt = job.metadata.publish_at;

  const token = await accessToken();
  const response = await fetch(`${API}/upload/youtube/v3/videos?${params}`, {
    method: "POST",
    headers: {
      authorization: `Bearer ${token}`,
      "content-type": "application/json; charset=UTF-8",
      "x-upload-content-length": String(job.size_bytes),
      "x-upload-content-type": job.mime_type
    },
    body: JSON.stringify(body)
  });
  if (!response.ok) {
    const error = await response.text();
    throw new Error(`Could not create YouTube upload session (${response.status}): ${error.slice(0, 500)}`);
  }
  const location = response.headers.get("location");
  if (!location) throw new Error("YouTube did not return a resumable upload URL.");
  job.upload_url = location;
  job.status = "uploading";
  job.message = "Resumable upload session created.";
  await persistJobs();
}

async function queryUploadOffset(job) {
  const response = await fetch(job.upload_url, {
    method: "PUT",
    headers: {
      authorization: `Bearer ${await accessToken()}`,
      "content-range": `bytes */${job.size_bytes}`
    },
    body: Buffer.alloc(0)
  });
  if (response.status === 200 || response.status === 201) {
    const result = await response.json();
    return { complete: true, result };
  }
  if (response.status !== 308) {
    const text = await response.text();
    throw new Error(`Could not query resumable upload state (${response.status}): ${text.slice(0, 400)}`);
  }
  const range = response.headers.get("range");
  const match = range?.match(/bytes=0-(\d+)/);
  return { complete: false, offset: match ? Number(match[1]) + 1 : 0 };
}

async function uploadChunks(job) {
  const handle = await fs.open(job.file_path, "r");
  try {
    while (job.uploaded_bytes < job.size_bytes) {
      const offset = job.uploaded_bytes;
      const length = Math.min(CHUNK_SIZE, job.size_bytes - offset);
      const buffer = Buffer.alloc(length);
      const { bytesRead } = await handle.read(buffer, 0, length, offset);
      if (bytesRead !== length) throw new Error("The video file changed or was truncated during upload.");
      let acknowledged = false;
      let lastError = null;

      for (let attempt = 1; attempt <= 5 && !acknowledged; attempt += 1) {
        try {
          const end = offset + length - 1;
          const response = await fetch(job.upload_url, {
            method: "PUT",
            headers: {
              authorization: `Bearer ${await accessToken()}`,
              "content-type": job.mime_type,
              "content-range": `bytes ${offset}-${end}/${job.size_bytes}`
            },
            body: buffer
          });

          if (response.status === 200 || response.status === 201) {
            const result = await response.json();
            job.result = {
              video_id: result.id,
              url: youtubeVideoUrl(result.id),
              title: result.snippet?.title || job.metadata.title,
              privacy_status: result.status?.privacyStatus,
              upload_status: result.status?.uploadStatus
            };
            job.uploaded_bytes = job.size_bytes;
            job.progress = 1;
            job.status = "complete";
            job.message = "YouTube confirmed the upload and returned a video ID.";
            await persistJobs();
            return;
          }

          if (response.status === 308) {
            const range = response.headers.get("range");
            const match = range?.match(/bytes=0-(\d+)/);
            const nextOffset = match ? Number(match[1]) + 1 : 0;
            if (nextOffset <= offset) {
              throw new Error("YouTube did not acknowledge the uploaded chunk.");
            }
            job.uploaded_bytes = nextOffset;
            job.progress = nextOffset / job.size_bytes;
            job.message = `Uploaded ${nextOffset} of ${job.size_bytes} bytes.`;
            await persistJobs();
            acknowledged = true;
            continue;
          }

          const errorText = await response.text();
          throw new Error(`YouTube upload chunk failed (${response.status}): ${errorText.slice(0, 500)}`);
        } catch (error) {
          lastError = error;
          if (attempt === 5) break;
          await new Promise((resolve) => setTimeout(resolve, Math.min(attempt * 1500, 6000)));
          const state = await queryUploadOffset(job);
          if (state.complete) {
            const result = state.result;
            job.result = {
              video_id: result.id,
              url: youtubeVideoUrl(result.id),
              title: result.snippet?.title || job.metadata.title,
              privacy_status: result.status?.privacyStatus,
              upload_status: result.status?.uploadStatus
            };
            job.uploaded_bytes = job.size_bytes;
            job.progress = 1;
            job.status = "complete";
            job.message = "YouTube confirmed the upload and returned a video ID.";
            await persistJobs();
            return;
          }
          if (state.offset > offset) {
            job.uploaded_bytes = state.offset;
            job.progress = state.offset / job.size_bytes;
            await persistJobs();
            acknowledged = true;
          }
        }
      }
      if (!acknowledged) throw lastError || new Error("Upload chunk could not be confirmed.");
    }
  } finally {
    await handle.close();
  }
  throw new Error("Upload ended without a YouTube video ID.");
}

async function executeUpload(job) {
  job.status = "uploading";
  job.error = undefined;
  await persistJobs();
  try {
    if (!job.upload_url) await createUploadSession(job);
    const state = await queryUploadOffset(job);
    if (state.complete) {
      const result = state.result;
      job.result = {
        video_id: result.id,
        url: youtubeVideoUrl(result.id),
        title: result.snippet?.title || job.metadata.title,
        privacy_status: result.status?.privacyStatus,
        upload_status: result.status?.uploadStatus
      };
      job.uploaded_bytes = job.size_bytes;
      job.progress = 1;
      job.status = "complete";
      job.message = "YouTube confirmed the upload and returned a video ID.";
    } else {
      job.uploaded_bytes = state.offset;
      job.progress = state.offset / job.size_bytes;
      await uploadChunks(job);
    }
  } catch (error) {
    job.status = "failed";
    job.error = error.message;
    job.message = "YouTube upload failed. Review the error, then resume if the resumable session is still valid.";
  }
  await persistJobs();
}

function publicJob(job) {
  return {
    job_id: job.job_id,
    status: job.status,
    progress: job.progress,
    uploaded_bytes: job.uploaded_bytes,
    size_bytes: job.size_bytes,
    title: job.metadata.title,
    result: job.result,
    error: job.error,
    message: job.message
  };
}

async function startUpload(args) {
  const { filePath, size } = await resolveWorkspaceFile(args.file_path);
  if (size <= 0 || size > MAX_VIDEO_SIZE) throw new Error("Video file is empty or exceeds YouTube's 256 GB limit.");
  if (!args.title?.trim() || args.title.length > 100) throw new Error("title must contain 1-100 characters.");
  if ((args.description || "").length > 5000) throw new Error("description cannot exceed 5,000 characters.");
  if (args.tags?.length > 500) throw new Error("tags cannot contain more than 500 entries.");
  const publishAt = validatePublishAt(args.publish_at);
  const privacyStatus = args.privacy_status || "private";
  if (publishAt && privacyStatus !== "private") throw new Error("Scheduled videos must use privacy_status='private'.");

  const mimeType = videoMimeType(filePath);
  if (!mimeType) {
    throw new Error("Unsupported video extension. Use MP4, MOV, WebM, AVI, MPEG, 3GP, WMV, FLV, or MKV.");
  }

  const job = {
    job_id: randomUUID(),
    status: "queued",
    progress: 0,
    uploaded_bytes: 0,
    size_bytes: size,
    file_path: filePath,
    mime_type: mimeType,
    metadata: {
      title: args.title.trim(),
      description: args.description || "",
      tags: args.tags || [],
      category_id: args.category_id || "22",
      privacy_status: privacyStatus,
      notify_subscribers: Boolean(args.notify_subscribers),
      made_for_kids: args.made_for_kids,
      publish_at: publishAt
    },
    created_at: new Date().toISOString(),
    message: "Upload job queued."
  };
  jobs.set(job.job_id, job);
  await persistJobs();
  job.task = executeUpload(job);
  return { ...publicJob(job), note: "Poll youtube_upload_status until the status is complete or failed." };
}

async function channelInfo() {
  const data = await apiRequest(`${API}/youtube/v3/channels?part=id,snippet,statistics,contentDetails&mine=true&maxResults=1`);
  const channel = data.items?.[0];
  if (!channel) throw new Error("No YouTube channel was found for the connected Google account.");
  return {
    channel_id: channel.id,
    title: channel.snippet?.title,
    description: channel.snippet?.description,
    custom_url: channel.snippet?.customUrl,
    subscriber_count: channel.statistics?.subscriberCount,
    video_count: channel.statistics?.videoCount,
    uploads_playlist_id: channel.contentDetails?.relatedPlaylists?.uploads
  };
}

async function listVideos(args) {
  const channel = await channelInfo();
  const params = new URLSearchParams({
    part: "snippet,contentDetails",
    playlistId: channel.uploads_playlist_id,
    maxResults: String(Math.max(1, Math.min(args.max_results || 10, 50)))
  });
  if (args.page_token) params.set("pageToken", args.page_token);
  const playlist = await apiRequest(`${API}/youtube/v3/playlistItems?${params}`);
  const ids = (playlist.items || []).map((item) => item.contentDetails?.videoId).filter(Boolean);
  let videos = [];
  if (ids.length) {
    const details = await apiRequest(`${API}/youtube/v3/videos?part=snippet,status,statistics&id=${ids.join(",")}`);
    videos = (details.items || []).map((video) => ({
      video_id: video.id,
      title: video.snippet?.title,
      description: video.snippet?.description,
      published_at: video.snippet?.publishedAt,
      privacy_status: video.status?.privacyStatus,
      upload_status: video.status?.uploadStatus,
      view_count: video.statistics?.viewCount,
      url: youtubeVideoUrl(video.id)
    }));
  }
  return { items: videos, next_page_token: playlist.nextPageToken || null };
}

async function updateVideo(args) {
  const requested = ["title", "description", "tags", "category_id", "privacy_status"];
  if (!requested.some((key) => args[key] !== undefined)) {
    throw new Error("Provide at least one field to update.");
  }
  if (args.title !== undefined && (!args.title.trim() || args.title.length > 100)) {
    throw new Error("title must contain 1-100 characters.");
  }
  const current = await apiRequest(`${API}/youtube/v3/videos?part=snippet,status&id=${encodeURIComponent(args.video_id)}`);
  const video = current.items?.[0];
  if (!video) throw new Error("Video not found or it is not editable by this channel.");

  const body = { id: args.video_id };
  const parts = [];
  if (["title", "description", "tags", "category_id"].some((key) => args[key] !== undefined)) {
    const source = video.snippet || {};
    body.snippet = {
      title: args.title ?? source.title,
      description: args.description ?? source.description ?? "",
      categoryId: args.category_id ?? source.categoryId ?? "22"
    };
    if (args.tags !== undefined) body.snippet.tags = args.tags;
    else if (source.tags) body.snippet.tags = source.tags;
    for (const field of ["defaultLanguage", "defaultAudioLanguage"]) {
      if (source[field]) body.snippet[field] = source[field];
    }
    parts.push("snippet");
  }
  if (args.privacy_status !== undefined) {
    body.status = { privacyStatus: args.privacy_status };
    parts.push("status");
  }
  const updated = await apiRequest(
    `${API}/youtube/v3/videos?part=${parts.join(",")}`,
    { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }
  );
  return {
    video_id: updated.id,
    title: updated.snippet?.title,
    privacy_status: updated.status?.privacyStatus,
    url: youtubeVideoUrl(updated.id)
  };
}

async function setThumbnail(args) {
  const { filePath, size } = await resolveWorkspaceFile(args.file_path);
  if (size <= 0 || size > MAX_THUMBNAIL_SIZE) throw new Error("Thumbnail must be between 1 byte and 2 MiB.");
  const extension = path.extname(filePath).toLowerCase();
  const mimeType = extension === ".png" ? "image/png" : extension === ".jpg" || extension === ".jpeg" ? "image/jpeg" : null;
  if (!mimeType) throw new Error("Thumbnail must be a .jpg, .jpeg, or .png file.");
  const bytes = await fs.readFile(filePath);
  const data = await apiRequest(
    `${API}/upload/youtube/v3/thumbnails/set?uploadType=media&videoId=${encodeURIComponent(args.video_id)}`,
    { method: "POST", headers: { "content-type": mimeType }, body: bytes }
  );
  return {
    video_id: args.video_id,
    thumbnail_url: data.items?.[0]?.default?.url || data.items?.[0]?.url || null,
    updated: true
  };
}

async function callTool(name, args) {
  switch (name) {
    case "youtube_connect":
      return {
        connected: false,
        setup: [
          "Create a Google Cloud project and enable YouTube Data API v3.",
          "Create an OAuth Client ID with application type Desktop app and download its JSON file.",
          "On your own computer, run: node scripts/google-oauth-setup.mjs /path/to/client_secret.json",
          "Open the URL printed by the helper and approve access to your YouTube channel.",
          "Copy the GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, and GOOGLE_REFRESH_TOKEN values printed by the helper.",
          "In Claude, open Customize > Plugins > Noxthira Uploader > Configure and save all three values. They are stored as sensitive plugin settings.",
          "Start a new Claude Code Web session and call youtube_connection_status."
        ],
        required_scope: SCOPES[0]
      };
    case "youtube_connection_status": {
      if (!env.GOOGLE_CLIENT_ID || !env.GOOGLE_CLIENT_SECRET || !env.GOOGLE_REFRESH_TOKEN) {
        return { connected: false, reason: "OAuth credentials are missing. Call youtube_connect for setup steps." };
      }
      const info = await channelInfo();
      return { connected: true, channel: info };
    }
    case "youtube_channel_info":
      return await channelInfo();
    case "youtube_upload_video":
      return await startUpload(args);
    case "youtube_upload_status": {
      const job = jobs.get(args.job_id);
      if (!job) throw new Error("Upload job not found. Jobs are stored per Claude plugin installation.");
      return publicJob(job);
    }
    case "youtube_resume_upload": {
      const job = jobs.get(args.job_id);
      if (!job) throw new Error("Upload job not found.");
      if (!["interrupted", "failed"].includes(job.status)) {
        throw new Error(`Cannot resume a job in status '${job.status}'.`);
      }
      if (!job.upload_url) throw new Error("This job does not have a resumable URL. Start a new upload.");
      await resolveWorkspaceFile(job.file_path);
      job.task = executeUpload(job);
      return { ...publicJob(job), message: "Resumable upload restarted." };
    }
    case "youtube_list_videos":
      return await listVideos(args);
    case "youtube_update_video":
      return await updateVideo(args);
    case "youtube_set_thumbnail":
      return await setThumbnail(args);
    default:
      throw new Error(`Unknown tool: ${name}`);
  }
}

function send(message) {
  process.stdout.write(JSON.stringify(message) + "\n");
}

async function handleMessage(message) {
  if (!message || typeof message !== "object") return;
  const id = message.id;
  const method = message.method;
  if (method === "notifications/initialized" || method === "notifications/cancelled") return;

  if (method === "initialize") {
    send({
      jsonrpc: "2.0",
      id,
      result: {
        protocolVersion: message.params?.protocolVersion || "2024-11-05",
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: "noxthira-youtube", version: "0.1.0" }
      }
    });
    return;
  }
  if (method === "ping") {
    send({ jsonrpc: "2.0", id, result: {} });
    return;
  }
  if (method === "tools/list") {
    send({ jsonrpc: "2.0", id, result: { tools } });
    return;
  }
  if (method === "tools/call") {
    const name = message.params?.name;
    const args = message.params?.arguments || {};
    try {
      const value = await callTool(name, args);
      send({ jsonrpc: "2.0", id, result: resultText(value) });
    } catch (error) {
      send({ jsonrpc: "2.0", id, result: failText(error.message || String(error)) });
    }
    return;
  }
  if (id !== undefined) {
    send({
      jsonrpc: "2.0",
      id,
      error: { code: -32601, message: `Method not found: ${method}` }
    });
  }
}

await loadJobs();
const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
input.on("line", (line) => {
  if (!line.trim()) return;
  let message;
  try { message = JSON.parse(line); }
  catch (error) {
    console.error("Invalid JSON-RPC message:", error.message);
    return;
  }
  handleMessage(message).catch((error) => {
    console.error("MCP handler error:", error);
    if (message.id !== undefined) {
      send({
        jsonrpc: "2.0",
        id: message.id,
        error: { code: -32603, message: "Internal server error" }
      });
    }
  });
});
input.on("close", () => process.exit(0));
process.on("SIGTERM", () => process.exit(0));
