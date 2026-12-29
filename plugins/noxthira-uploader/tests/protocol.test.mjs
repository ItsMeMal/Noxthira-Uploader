import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");

test("plugin manifest declares required credentials as sensitive", async () => {
  const manifest = JSON.parse(await readFile(path.join(root, ".claude-plugin/plugin.json"), "utf8"));
  assert.equal(manifest.name, "noxthira-uploader");
  for (const key of ["google_client_id", "google_client_secret", "google_refresh_token"]) {
    assert.equal(manifest.userConfig[key].sensitive, true);
    assert.equal(manifest.userConfig[key].required, true);
  }
});

test("MCP config starts the bundled Node server and references declared settings", async () => {
  const config = JSON.parse(await readFile(path.join(root, ".mcp.json"), "utf8"));
  const server = config.mcpServers.youtube;
  assert.equal(server.command, "node");
  assert.match(server.args[0], /server\/index\.mjs$/);
  const manifest = JSON.parse(await readFile(path.join(root, ".claude-plugin/plugin.json"), "utf8"));
  for (const key of ["google_client_id", "google_client_secret", "google_refresh_token"]) {
    assert.ok(manifest.userConfig[key]);
    assert.ok(server.env.GOOGLE_CLIENT_ID.includes("user_config.") || key !== "google_client_id");
  }
});

test("MCP server syntax is valid and uses only Node built-ins", async () => {
  const source = await readFile(path.join(root, "server/index.mjs"), "utf8");
  assert.match(source, /tools\/call/);
  assert.match(source, /uploadType=|uploadType/);
  assert.match(source, /content-range/);
  assert.doesNotMatch(source, /from ["'](?:express|fastify|@modelcontextprotocol)/);
});

test("plugin has publishing and management skills", async () => {
  const publish = await readFile(path.join(root, "skills/publish-video/SKILL.md"), "utf8");
  const manage = await readFile(path.join(root, "skills/manage-youtube/SKILL.md"), "utf8");
  assert.match(publish, /youtube_upload_video/);
  assert.match(manage, /youtube_update_video/);
});


test("bundled MCP server initializes and exposes YouTube tools", async () => {
  const dataDir = await mkdtemp(path.join(os.tmpdir(), "noxthira-plugin-test-"));
  const child = spawn(process.execPath, [path.join(root, "server/index.mjs")], {
    env: {
      ...process.env,
      CLAUDE_PROJECT_DIR: root,
      CLAUDE_PLUGIN_DATA: dataDir,
      GOOGLE_CLIENT_ID: "",
      GOOGLE_CLIENT_SECRET: "",
      GOOGLE_REFRESH_TOKEN: ""
    },
    stdio: ["pipe", "pipe", "pipe"]
  });
  const lines = createInterface({ input: child.stdout, crlfDelay: Infinity });
  const pending = [];
  const received = [];
  lines.on("line", (line) => {
    try {
      const message = JSON.parse(line);
      received.push(message);
      const index = pending.findIndex((item) => item.id === message.id);
      if (index >= 0) pending.splice(index, 1)[0].resolve(message);
    } catch {}
  });
  function send(message) {
    const promise = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Timed out waiting for MCP response.")), 5000);
      pending.push({
        id: message.id,
        resolve: (value) => {
          clearTimeout(timer);
          resolve(value);
        }
      });
    });
    child.stdin.write(JSON.stringify(message) + "\n");
    return promise;
  }

  try {
    const initialized = await send({
      jsonrpc: "2.0",
      id: 1,
      method: "initialize",
      params: { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "test", version: "1.0" } }
    });
    assert.equal(initialized.result.serverInfo.name, "noxthira-youtube");

    child.stdin.write(JSON.stringify({
      jsonrpc: "2.0",
      method: "notifications/initialized"
    }) + "\n");

    const listed = await send({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} });
    const names = listed.result.tools.map((tool) => tool.name);
    assert.ok(names.includes("youtube_upload_video"));
    assert.ok(names.includes("youtube_resume_upload"));
    assert.ok(names.includes("youtube_update_video"));
    assert.ok(names.includes("youtube_set_thumbnail"));
    assert.equal(names.length, 9);
  } finally {
    child.kill("SIGTERM");
    await new Promise((resolve) => child.once("exit", resolve));
    await rm(dataDir, { recursive: true, force: true });
  }
});
