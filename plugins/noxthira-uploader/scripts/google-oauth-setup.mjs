#!/usr/bin/env node
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { randomBytes, createHash, timingSafeEqual } from "node:crypto";
import { pathToFileURL } from "node:url";

const input = process.argv[2];
if (!input || input === "--help") {
  console.log("Usage: node scripts/google-oauth-setup.mjs /path/to/client_secret.json");
  console.log("Use a Google OAuth Desktop app JSON downloaded from Google Cloud Console.");
  process.exit(input ? 0 : 2);
}

const secret = JSON.parse(await readFile(input, "utf8"));
const credentials = secret.installed || secret.web;
if (!credentials?.client_id || !credentials?.client_secret) {
  throw new Error("The JSON file must contain Google OAuth client_id and client_secret.");
}
const redirectHost = "127.0.0.1";
const server = createServer();
await new Promise((resolve) => server.listen(0, redirectHost, resolve));
const port = server.address().port;
const redirectUri = `http://${redirectHost}:${port}/oauth2callback`;
const state = randomBytes(24).toString("hex");
const verifier = randomBytes(48).toString("base64url");
const challenge = createHash("sha256").update(verifier).digest("base64url");
const scopes = ["https://www.googleapis.com/auth/youtube.force-ssl"];

const authUrl = new URL(credentials.auth_uri || "https://accounts.google.com/o/oauth2/v2/auth");
authUrl.search = new URLSearchParams({
  client_id: credentials.client_id,
  redirect_uri: redirectUri,
  response_type: "code",
  scope: scopes.join(" "),
  access_type: "offline",
  prompt: "consent",
  state,
  code_challenge: challenge,
  code_challenge_method: "S256"
}).toString();

console.log("\nOpen this URL in your browser and approve YouTube access:\n");
console.log(authUrl.toString());
console.log("\nWaiting for Google OAuth callback on this computer...\n");

const result = await new Promise((resolve, reject) => {
  const timeout = setTimeout(() => reject(new Error("OAuth timed out after 10 minutes.")), 10 * 60 * 1000);
  server.on("request", async (request, response) => {
    const url = new URL(request.url, redirectUri);
    if (url.pathname !== "/oauth2callback") {
      response.writeHead(404).end("Not found");
      return;
    }
    const returnedState = Buffer.from(url.searchParams.get("state") || "");
    const expectedState = Buffer.from(state);
    if (returnedState.length !== expectedState.length || !timingSafeEqual(returnedState, expectedState)) {
      response.writeHead(400).end("Invalid OAuth state. You can close this tab.");
      clearTimeout(timeout);
      reject(new Error("Google OAuth state did not match."));
      return;
    }
    const code = url.searchParams.get("code");
    if (!code) {
      response.writeHead(400).end("Google did not return an authorization code.");
      clearTimeout(timeout);
      reject(new Error(url.searchParams.get("error") || "OAuth authorization failed."));
      return;
    }
    response.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    response.end("<h2>YouTube connected</h2><p>Return to your terminal. You can close this tab.</p>");
    clearTimeout(timeout);
    resolve(code);
  });
});

server.close();

const tokenResponse = await fetch(credentials.token_uri || "https://oauth2.googleapis.com/token", {
  method: "POST",
  headers: { "content-type": "application/x-www-form-urlencoded" },
  body: new URLSearchParams({
    code: result,
    client_id: credentials.client_id,
    client_secret: credentials.client_secret,
    redirect_uri: redirectUri,
    grant_type: "authorization_code",
    code_verifier: verifier
  })
});
const tokenData = await tokenResponse.json();
if (!tokenResponse.ok || !tokenData.refresh_token) {
  throw new Error(
    `Google did not return a refresh token: ${tokenData.error_description || tokenData.error || tokenResponse.statusText}. Revoke the app and retry with prompt=consent.`
  );
}

console.log("\nOAuth setup complete. Copy these values into Noxthira Uploader > Configure.");
console.log("Keep the refresh token private; do not commit or paste it into chat.\n");
console.log(`GOOGLE_CLIENT_ID=${credentials.client_id}`);
console.log(`GOOGLE_CLIENT_SECRET=${credentials.client_secret}`);
console.log(`GOOGLE_REFRESH_TOKEN=${tokenData.refresh_token}`);
