// Where the sign-in is remembered, and invite links. The token stays in sessionStorage unless the person asked to be
// remembered, and it is only ever used for the repository it was given for.
const KEY = "register-helper:session";
const TOKEN = "register-helper:token";
const REPO = /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/;

let invited = null; // the last invite link, in case the browser stores nothing

function store(name) {
  try { return globalThis.window?.[name] ?? null; } catch { return null; }
}
const read = (name, key) => { try { return store(name)?.getItem(key) ?? null; } catch { return null; } };
const write = (name, key, value) => {
  try {
    if (value) store(name)?.setItem(key, value);
    else store(name)?.removeItem(key);
  } catch { /* storage blocked: the sign-in is simply not kept */ }
};

// Reads #repo=owner/name&key=TOKEN and takes it out of the address at once.
function takeLink() {
  const { location, history } = globalThis;
  const params = new URLSearchParams((location?.hash ?? "").slice(1));
  if (!params.has("repo") && !params.has("key")) return null;
  history?.replaceState(history.state, "", `${location.pathname}${location.search ?? ""}`);
  const repo = params.get("repo") ?? "";
  const key = params.get("key") ?? "";
  return REPO.test(repo) ? { repo, key: /^[A-Za-z0-9_-]{1,255}$/.test(key) ? key : "" } : null;
}

function stored() {
  let saved = {};
  try { saved = JSON.parse(read("localStorage", KEY)) ?? {}; } catch { saved = {}; }
  return {
    mode: saved.mode ?? null, repo: saved.repo || "", person: saved.person ?? null, remember: saved.remember === true,
    token: read("sessionStorage", TOKEN) || read("localStorage", TOKEN) || "",
  };
}

// {mode, repo, token, person, remember}; empty values when nothing was saved
export function loadSession() {
  const link = takeLink();
  const saved = stored();
  if (!link) return saved.mode === null && invited ? { ...invited } : saved;
  const same = saved.repo.toLowerCase() === link.repo.toLowerCase();
  const next = {
    mode: "github", repo: link.repo, token: link.key || (same ? saved.token : ""),
    person: same ? saved.person : null, remember: same && saved.remember,
  };
  // without a key the link only fills in the repository: nothing saved is touched
  if (link.key) {
    saveSession(next);
    invited = { ...next };
  }
  return next;
}

export function saveSession({ mode, repo, token, person, remember }) {
  write("localStorage", KEY, JSON.stringify({ mode, repo: repo ?? "", person: person ?? null, remember: !!remember }));
  write("sessionStorage", TOKEN, remember ? "" : token);
  write("localStorage", TOKEN, remember ? token : "");
}

export function clearSession() {
  invited = null;
  write("localStorage", KEY, "");
  write("sessionStorage", TOKEN, "");
  write("localStorage", TOKEN, "");
}

// "" when there is nothing to invite to (demo, local)
export function inviteLink({ mode, repo, token } = {}) {
  if (mode !== "github" || !REPO.test(repo ?? "") || !token) return "";
  const { origin, pathname } = globalThis.location;
  return `${origin}${pathname}#repo=${repo}&key=${encodeURIComponent(token)}`;
}
