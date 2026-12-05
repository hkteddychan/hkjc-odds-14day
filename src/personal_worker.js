/**
 * Phase-1 preview worker. This file is not the live worker.
 * wrangler.toml still points at src/worker_kv.js. Do not deploy this
 * over the public site.
 *
 * The odds and reports stay behind the local Python server
 * (`python3 -m personal serve`). This draft only proves an auth gate:
 * without PERSONAL_SITE_PASSWORD it will not open a session, and a
 * session still does not receive the odds payload from this worker.
 */

const sessions = new Map();

const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-robots-tag": "noindex",
};

function json(data, status = 200, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...JSON_HEADERS, ...extra },
  });
}

async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return new Uint8Array(digest);
}

function sameBytes(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a[i] ^ b[i];
  return diff === 0;
}

function readCookie(header) {
  if (!header) return "";
  for (const part of header.split(";")) {
    const [name, ...rest] = part.trim().split("=");
    if (name === "psession") return rest.join("=");
  }
  return "";
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname || "/";
    const password = env.PERSONAL_SITE_PASSWORD || "";

    if (path === "/" || path === "/index.html" || path === "/app.css" || path === "/app.js" || path === "/favicon.svg") {
      if (env.ASSETS) return env.ASSETS.fetch(request);
      return new Response("個人分析頁未綁定靜態檔。請用 python3 -m personal serve。", {
        status: 404,
        headers: { "content-type": "text/plain; charset=utf-8" },
      });
    }

    if (path === "/api/session" && request.method === "GET") {
      const token = readCookie(request.headers.get("Cookie"));
      const expiry = sessions.get(token) || 0;
      return json({ ok: true, authenticated: Boolean(token) && expiry > Date.now() });
    }

    if (path === "/api/session" && request.method === "POST") {
      if (!password) return json({ ok: false, error: "未設定個人密碼，拒絕開啟" }, 503);
      let body = {};
      try { body = await request.json(); } catch (_err) { body = {}; }
      const given = await sha256(String(body.password || ""));
      const expected = await sha256(password);
      if (!sameBytes(given, expected)) return json({ ok: false, error: "密碼不正確" }, 401);
      const token = crypto.randomUUID() + crypto.randomUUID();
      sessions.set(token, Date.now() + 12 * 60 * 60 * 1000);
      return json({ ok: true, authenticated: true }, 200, {
        "set-cookie": `psession=${token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=43200`,
      });
    }

    if (!path.startsWith("/api/")) return json({ ok: false, error: "找不到頁面" }, 404);

    const token = readCookie(request.headers.get("Cookie"));
    if (!token || (sessions.get(token) || 0) <= Date.now()) {
      return json({ ok: false, error: "未登入" }, 401);
    }
    if (path === "/api/session" && request.method === "DELETE") {
      sessions.delete(token);
      return json({ ok: true }, 200, { "set-cookie": "psession=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0" });
    }
    return json({
      ok: false,
      error: "這個預覽 Worker 不提供賠率。請在本機用已認證的 python3 -m personal serve，避免把分析站做成公開無鎖接口。",
    }, 503);
  },
};
