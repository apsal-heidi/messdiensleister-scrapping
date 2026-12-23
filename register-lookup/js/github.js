// Small client for the GitHub contents API of one repository. The token never appears in errors or logs.

export class StoreError extends Error {
  constructor(code, message, extra = {}) {
    super(message);
    this.name = "StoreError";
    this.code = code;
    Object.assign(this, extra);
  }
}

const API = "https://api.github.com";
const JSON_TYPE = "application/vnd.github+json";
const RAW_TYPE = "application/vnd.github.raw+json";
const REPO = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/(?!\.{1,2}$)[A-Za-z0-9._-]{1,100}$/;
const BRANCH = /^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$/;

export function encodeBase64(text) {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

export function decodeBase64(data) {
  const binary = atob(data.replace(/\s/g, ""));
  return new TextDecoder().decode(Uint8Array.from(binary, (c) => c.charCodeAt(0)));
}

export function createGitHub({ repo, token, branch, fetch: fetchFn, now = Date.now }) {
  if (typeof repo !== "string" || !REPO.test(repo)) throw new StoreError("not_found", "Write the repository as owner/name.");
  if (branch && !BRANCH.test(branch)) throw new StoreError("not_found", "That branch name is not valid.");
  const secret = typeof token === "string" ? token.trim() : "";
  if (!/^[A-Za-z0-9_-]+$/.test(secret)) throw new StoreError("bad_token", "That does not look like a GitHub token.");
  const doFetch = fetchFn ?? ((...args) => globalThis.fetch(...args));
  const base = `${API}/repos/${repo}`;
  const cache = new Map(); // url -> {etag, value}

  async function request(url, { method = "GET", accept = JSON_TYPE, etag, body } = {}) {
    const headers = { Accept: accept, "X-GitHub-Api-Version": "2022-11-28", Authorization: `Bearer ${secret}` };
    if (etag) headers["If-None-Match"] = etag;
    if (body) headers["Content-Type"] = "application/json";
    let response;
    try {
      response = await doFetch(url, { method, headers, body, cache: "no-store", signal: AbortSignal.timeout(30000) });
    } catch {
      throw new StoreError("offline", "GitHub could not be reached.");
    }
    const { status } = response;
    if (response.ok || status === 304 || status === 404) return response;
    if (status === 401) throw new StoreError("bad_token", "GitHub refused the token. It may be mistyped or expired.");
    if (status === 403 || status === 429) {
      const after = Number(response.headers.get("retry-after"));
      const spent = response.headers.get("x-ratelimit-remaining") === "0";
      const text = await response.text().catch(() => "");
      if (status === 429 || after || spent || /rate limit/i.test(text)) {
        const reset = Number(response.headers.get("x-ratelimit-reset")) * 1000;
        const retryAt = after ? now() + after * 1000 : spent && reset ? reset : now() + 60000;
        throw new StoreError("offline", "GitHub's rate limit is reached. Saving continues shortly.", { retryAt });
      }
      throw new StoreError("no_access", "The token may not do this. It needs Contents: read and write on the data repository.");
    }
    if (method === "PUT" && (status === 409 || status === 422)) throw new StoreError("conflict", "The file changed meanwhile.");
    if (status >= 500) throw new StoreError("offline", "GitHub has a problem right now.");
    throw new StoreError("no_access", `GitHub answered with status ${status}.`);
  }

  // GET with ETag; parse() turns a fresh response into the value kept for later 304 answers. null = 404.
  async function cached(url, parse, accept) {
    const hit = cache.get(url);
    const response = await request(url, { etag: hit?.etag, accept });
    if (response.status === 304 && hit) return hit.value;
    if (response.status === 404) {
      cache.delete(url);
      return null;
    }
    let value;
    try {
      value = await parse(response);
    } catch (error) {
      if (error instanceof StoreError) throw error;
      throw new StoreError("offline", "GitHub's answer could not be read.");
    }
    cache.set(url, { etag: response.headers.get("etag"), value });
    return value;
  }

  const contents = (path) => `${base}/contents/${path}${branch ? `?ref=${encodeURIComponent(branch)}` : ""}`;

  return {
    async checkRepo() {
      const response = await request(base);
      if (response.status === 404) throw new StoreError("not_found", "Repository not found, or the token may not see it.");
      const info = await response.json().catch(() => ({}));
      if (info.permissions && info.permissions.push === false) {
        throw new StoreError("no_access", "You can read this repository but not write to it.");
      }
    },
    // {text, sha} or null
    read(path) {
      return cached(contents(path), async (response) => {
        const file = await response.json();
        if (file.encoding === "base64" && (file.content || file.size === 0)) {
          return { text: decodeBase64(file.content), sha: file.sha };
        }
        // over 1 MB the JSON answer has no content
        const raw = await request(contents(path), { accept: RAW_TYPE });
        if (raw.status === 404) throw new StoreError("offline", "A file disappeared while reading.");
        return { text: await raw.text(), sha: file.sha };
      });
    },
    // [{name, sha}]; a missing folder is empty
    async list(path) {
      const items = await cached(contents(path), async (response) => {
        const body = await response.json();
        return Array.isArray(body) ? body.map(({ name, sha }) => ({ name, sha })) : [];
      });
      return items ?? [];
    },
    async write(path, text, sha, message) {
      const body = JSON.stringify({ message, content: encodeBase64(text), sha: sha ?? undefined, branch: branch || undefined });
      const response = await request(`${base}/contents/${path}`, { method: "PUT", body });
      if (response.status === 404) throw new StoreError("no_access", "The token may not write to this repository.");
      cache.delete(contents(path));
    },
    forget(path) {
      cache.delete(contents(path));
    },
  };
}
