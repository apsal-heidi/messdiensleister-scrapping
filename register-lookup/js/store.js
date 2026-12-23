// The store behind the UI: merged state, unsaved changes, saving and polling. See ../../CONTRACT.md.
import {
  NAME_MAX, NOTE_MAX, cleanFile, cleanLabels, cleanName, cleanQueue, cleanSettings, cleanUploadUrl, emptyFile,
  emptyQueue, isLeadId, isPersonId, mergeFiles, mergeState, newerEntry, refill, release,
} from "./model.js";
import { StoreError, createGitHub } from "./github.js";
import { demoLeads } from "./demo.js";

export { StoreError };

const PREFIX = "register-helper:";
const ATTEMPTS = 25; // enough for a dozen people writing the queue at the same moment
const SLOW_MS = 60000; // leads.json and settings.json change rarely

function memoryStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    key: (i) => [...map.keys()][i] ?? null,
    get length() { return map.size; },
  };
}

function browserStorage() {
  try {
    if (typeof window !== "undefined" && window.localStorage) return window.localStorage;
  } catch { /* storage blocked */ }
  return memoryStorage();
}

function parseJson(text) {
  try { return JSON.parse(text); } catch { return undefined; }
}

const text = (v) => (typeof v === "string" ? v : "");

export function cleanLeads(raw) {
  if (!raw || !Array.isArray(raw.leads)) throw new StoreError("bad_data", "leads.json is not in the expected form.");
  const seen = new Set();
  const out = [];
  for (const l of raw.leads) {
    if (!l || !isLeadId(l.id) || !text(l.name) || seen.has(l.id)) continue;
    seen.add(l.id);
    const r = l.register;
    const register = r && ["HRA", "HRB", "GnR", "PR", "VR"].includes(r.type) && /^\d+$/.test(r.number)
      ? { type: r.type, number: String(r.number), suffix: text(r.suffix) } : null;
    out.push({
      id: l.id, also: Array.isArray(l.also) ? l.also.filter(isLeadId) : [], name: l.name, street: text(l.street),
      postcode: text(l.postcode), city: text(l.city), legal_form: text(l.legal_form), register,
      court: text(l.court) || null, open: l.open === "DK" ? "DK" : "AD", hint: text(l.hint), also_ad: text(l.also_ad),
      rank: Number.isFinite(l.rank) ? l.rank : out.length + 1,
    });
  }
  if (raw.leads.length && !out.length) throw new StoreError("bad_data", "leads.json holds no usable company.");
  return out.sort((a, b) => a.rank - b.rank);
}

/* ---------- backends: load(), poll(slow), save(person, batch, known), updateQueue(apply) ---------- */

function demoBackend() {
  const files = new Map();
  let queue = emptyQueue();
  const poll = async () => ({ queue, files: [...files.values()] });
  return {
    async load() { return { leads: demoLeads(), settings: cleanSettings(null), ...(await poll()) }; },
    poll,
    async save(person, batch) {
      const merged = mergeFiles(files.get(person) ?? emptyFile(person), batch);
      files.set(person, merged);
      return merged;
    },
    async updateQueue(apply) { return (queue = await apply(queue)); },
  };
}

function localBackend({ storage, fetch: fetchFn, leadsUrl, locks = globalThis.navigator?.locks }) {
  const queueKey = `${PREFIX}local:queue`;
  const filePrefix = `${PREFIX}local:progress:`;
  const file = (person) => cleanFile(parseJson(storage.getItem(filePrefix + person)), person);

  function readQueue() {
    const text = storage.getItem(queueKey);
    if (text === null) return emptyQueue();
    const queue = cleanQueue(parseJson(text));
    if (!queue) throw new StoreError("bad_data", "The list of who holds which firm is damaged in this browser.");
    return queue;
  }

  async function poll() {
    const files = [];
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      const person = key?.startsWith(filePrefix) ? key.slice(filePrefix.length) : "";
      if (isPersonId(person)) files.push(file(person));
    }
    return { queue: readQueue(), files };
  }

  return {
    async load() {
      let response;
      try {
        const get = fetchFn ?? ((...args) => globalThis.fetch(...args));
        response = await get(leadsUrl ?? new URL("../leads.local.json", import.meta.url), { cache: "no-store" });
      } catch {
        throw new StoreError("offline", "leads.local.json could not be loaded.");
      }
      if (!response.ok) throw new StoreError("no_leads", "There is no leads.local.json next to index.html.");
      const raw = await response.json().catch(() => undefined);
      const leads = cleanLeads(raw);
      return { leads, settings: { upload_url: cleanUploadUrl(raw.upload_url) }, ...(await poll()) };
    },
    poll,
    async save(person, batch) {
      const merged = mergeFiles(file(person), batch);
      storage.setItem(filePrefix + person, JSON.stringify(merged));
      return merged;
    },
    updateQueue(apply) {
      const change = async () => {
        const next = await apply(readQueue());
        storage.setItem(queueKey, JSON.stringify(next));
        return next;
      };
      // one tab at a time, where the browser can do that
      return locks ? locks.request(queueKey, change) : change();
    },
  };
}

function githubBackend(options) {
  const gh = createGitHub(options);
  const sleep = options.sleep ?? ((ms) => new Promise((done) => setTimeout(done, ms)));
  const backoff = options.backoffMs ?? 200;
  const shas = new Map();
  let leadsSha = null;

  function parseQueue(file) {
    if (!file) return emptyQueue();
    const queue = cleanQueue(parseJson(file.text));
    // never written over: it says who holds which firm
    if (!queue) throw new StoreError("bad_data", "queue.json is damaged. Repair it in the data repository (its history has earlier versions).");
    return queue;
  }

  async function poll(slow) {
    const out = { files: [] };
    const read = new Map(); // remembered only when the whole poll worked
    let sha = leadsSha;
    if (slow) {
      const file = await gh.read("leads.json");
      if (!file) throw new StoreError("no_leads", "The repository has no leads.json.");
      if (file.sha !== leadsSha) out.leads = cleanLeads(parseJson(file.text));
      sha = file.sha;
      const settings = await gh.read("settings.json");
      out.settings = cleanSettings(settings ? parseJson(settings.text) : null);
    }
    // the queue before the progress files: a mark is never older than the claim it belongs to
    out.queue = parseQueue(await gh.read("queue.json"));
    for (const { name, sha: fileSha } of await gh.list("progress")) {
      const person = /^(p\d{8,15})\.json$/.exec(name)?.[1];
      if (!person || shas.get(person) === fileSha) continue;
      const file = await gh.read(`progress/${person}.json`);
      if (!file) continue;
      out.files.push(cleanFile(parseJson(file.text), person));
      read.set(person, fileSha);
    }
    leadsSha = sha;
    read.forEach((value, person) => shas.set(person, value));
    return out;
  }

  // Read, apply, write; everything again from the fresh file when somebody else wrote in between, or when the
  // answer got lost (then the fresh file may already hold the change, and apply leaves it alone).
  async function update(path, apply) {
    let lost = 0;
    for (let attempt = 0; attempt < ATTEMPTS; attempt += 1) {
      const file = await gh.read(path);
      const { value, content, message } = await apply(file);
      if (content === null) return value;
      try {
        await gh.write(path, content, file?.sha, message);
        return value;
      } catch (error) {
        gh.forget(path);
        const retry = error.code === "conflict" || (error.code === "offline" && !error.retryAt && (lost += 1) < 3);
        if (!retry) throw error;
        await sleep(Math.random() * Math.min(backoff * 2 ** attempt, backoff * 10));
      }
    }
    throw new StoreError("offline", "Saving did not work because the file kept changing. It will be tried again.");
  }

  return {
    async load() {
      await gh.checkRepo();
      leadsSha = null;
      return poll(true);
    },
    poll,
    save(person, batch, known) {
      return update(`progress/${person}.json`, (file) => {
        const raw = file ? parseJson(file.text) : null;
        // never write over a file that cannot be read: its entries would be gone
        if (file && raw === undefined) {
          throw new StoreError("bad_data", `progress/${person}.json is damaged. Repair or delete it in the repository.`);
        }
        const remote = cleanFile(raw, person);
        const merged = mergeFiles(mergeFiles(known ?? emptyFile(person), remote), batch);
        const same = file && JSON.stringify(merged) === JSON.stringify(remote);
        return { value: merged, content: same ? null : `${JSON.stringify(merged, null, 1)}\n`, message: `Update progress ${person}` };
      });
    },
    updateQueue(apply) {
      return update("queue.json", async (file) => {
        const queue = parseQueue(file);
        const next = await apply(queue);
        return { value: next, content: next === queue ? null : `${JSON.stringify(next, null, 1)}\n`, message: "Update queue" };
      });
    },
  };
}

/* ---------- unsaved changes ---------- */

const isEmpty = (f) => !Object.keys(f.entries).length && !f.opened.length && !f.working_on;

// What of `pending` is not yet covered by the saved file.
function unsaved(pending, saved) {
  const out = emptyFile(pending.person);
  for (const [lead, entry] of Object.entries(pending.entries)) {
    const other = saved.entries[lead];
    if (!other || (newerEntry(other, entry) === entry && JSON.stringify(other) !== JSON.stringify(entry))) {
      out.entries[lead] = entry;
    }
  }
  const have = new Set(saved.opened.map((o) => `${o.lead} ${o.at}`));
  out.opened = pending.opened.filter((o) => !have.has(`${o.lead} ${o.at}`));
  const w = pending.working_on;
  if (w && !(saved.working_on && Date.parse(saved.working_on.at) >= Date.parse(w.at))) out.working_on = w;
  return out;
}

export function csvCell(value) {
  let cell = String(value ?? "");
  if (/^\s*[=+\-@]/.test(cell) || /^[\t\r\n]/.test(cell)) cell = `'${cell}`;
  return `"${cell.replace(/"/g, '""')}"`;
}

/* ---------- store ---------- */

function newPersonId() {
  return `p${Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b % 10).join("")}`;
}

export function createStore(options = {}) {
  const { mode } = options;
  if (!["demo", "local", "github"].includes(mode)) throw new Error("unknown mode");
  const now = options.now ?? Date.now;
  const storage = mode === "demo" ? memoryStorage() : options.storage ?? browserStorage();
  const win = options.window ?? (typeof window !== "undefined" ? window : null);
  const doc = options.document ?? (typeof document !== "undefined" ? document : null);
  const debounceMs = options.debounceMs ?? (mode === "github" ? 1500 : 0);
  const pollMs = options.pollMs ?? 5000;
  const retryMs = options.retryMs ?? 5000;
  const scope = mode === "github" ? `${String(options.repo).toLowerCase()}@${options.branch ?? ""}` : mode;
  const joinKey = `${PREFIX}join:${scope}`;

  let backend = null;
  let connected = false;
  let closed = false;
  let leads = [];
  let settings = cleanSettings(null);
  let queue = emptyQueue(); // only ever what was read or successfully written
  let queueVersion = 0;
  let person = null;
  let wantRefill = false; // false, "auto" (seen while polling) or "explicit" (joined, came back, marked)
  let refillRunning = false;
  let lastSlow = 0;
  const files = new Map(); // as last read or written
  const pending = new Map(); // person -> changes not yet saved
  const listeners = new Set();
  let failure = null;
  let lastSync = null;
  let saving = false;
  let writes = Promise.resolve();
  let refreshing = null;
  let saveTimer = null;
  let pollTimer = null;
  let delay = retryMs;
  let blockedUntil = 0;
  let signature = "";
  let detach = [];

  const clock = () => now();
  const pendingKey = (p) => `${PREFIX}pending:${scope}:${p}`;

  // Bring memory and storage together (another tab of the same person shares the key), dropping what `saved` covers.
  function keep(p, saved) {
    const inStorage = cleanFile(parseJson(storage.getItem(pendingKey(p))), p);
    let file = mergeFiles(pending.get(p) ?? emptyFile(p), inStorage, clock());
    if (saved) file = unsaved(file, saved);
    try {
      if (isEmpty(file)) storage.removeItem(pendingKey(p));
      else storage.setItem(pendingKey(p), JSON.stringify(file));
    } catch { /* storage full or blocked: the change stays in memory */ }
    if (isEmpty(file)) pending.delete(p);
    else pending.set(p, file);
  }

  const view = (of = queue) => mergeState(settings, [...files.values(), ...pending.values()], of, clock());

  // Would a refill of `of` change anything, as far as this store knows?
  function refilled(of, who) {
    const state = view(of);
    return refill(of, state.entries, leads, who, clock(), state.activity);
  }

  function pendingCount() {
    const ids = new Set();
    for (const f of pending.values()) {
      Object.keys(f.entries).forEach((id) => ids.add(id));
      f.opened.forEach((o) => ids.add(o.lead));
      if (f.working_on) ids.add(f.working_on.lead);
    }
    return ids.size;
  }

  function sync() {
    const count = pendingCount();
    const status = saving ? "saving" : failure ? (failure.code === "offline" ? "offline" : "error") : count ? "saving" : "saved";
    return { status, pending: count, lastSync, message: failure ? failure.message : "" };
  }

  function snapshot() {
    const current = person && queue.people[person];
    const refilling = !!current && (refillRunning || (!!wantRefill && !failure)) && refilled(queue, person) !== queue;
    return { leads, state: view(), person: current ? { id: person, name: current.name } : null, sync: sync(), refilling };
  }

  function emit() {
    if (closed) return;
    const snap = snapshot();
    const { status, pending: count, message } = snap.sync;
    const { activity, ...shown } = snap.state;
    const next = JSON.stringify([shown, snap.person, leads, status, count, message, snap.refilling]);
    if (next === signature) return;
    signature = next;
    for (const fn of listeners) {
      try { fn(snap); } catch (error) { console.error(error); }
    }
  }

  function schedule(ms) {
    if (closed || saveTimer !== null || !connected) return;
    saveTimer = setTimeout(() => { saveTimer = null; flush(); }, Math.max(ms, blockedUntil - clock()));
  }

  function fail(error) {
    failure = error instanceof StoreError ? error : new StoreError("offline", "Something went wrong while syncing.");
    if (failure.retryAt) blockedUntil = failure.retryAt;
  }

  async function savePending() {
    for (const p of [...pending.keys()]) {
      keep(p);
      const batch = pending.get(p);
      if (!batch) continue;
      const saved = await backend.save(p, structuredClone(batch), files.get(p));
      files.set(p, mergeFiles(files.get(p) ?? emptyFile(p), saved, clock()));
      keep(p, saved);
    }
  }

  function apply(data) {
    if (data.leads) leads = data.leads;
    if (data.settings) settings = data.settings;
    if (data.queue) queue = data.queue;
    for (const file of data.files) {
      files.set(file.person, mergeFiles(files.get(file.person) ?? emptyFile(file.person), file, clock()));
    }
  }

  // The one way firms are given out: on the queue as it is now, and visible here only once it is written.
  async function changeQueue(change) {
    queue = await backend.updateQueue(change);
    queueVersion += 1;
  }

  // Claims firms for `who` on top of `base`. Before anybody's firms are taken over, the marks are read again.
  async function claim(base, who) {
    let next = refilled(base, who);
    const takesOver = Object.entries(base.claims).some(([id, c]) => next.claims[id]?.by !== c.by);
    if (takesOver) {
      const { queue: ignored, ...data } = await backend.poll(false);
      apply(data);
      next = refilled(base, who);
    }
    return next;
  }

  async function refillNow() {
    const want = wantRefill;
    const who = person;
    wantRefill = false;
    if (!want || !who) return;
    refillRunning = true;
    emit();
    try {
      await changeQueue((remote) => {
        let base = remote;
        // marking or coming back ends the pause after "hand back"
        if (want === "explicit" && base.people[who]?.paused) {
          const { paused, ...rest } = base.people[who];
          base = { ...base, people: { ...base.people, [who]: rest } };
        }
        return claim(base, who);
      });
    } catch (error) {
      wantRefill ||= want;
      throw error;
    } finally {
      refillRunning = false;
    }
  }

  // save what is waiting, then fill the list up
  async function saveAll() {
    if (!pending.size && !wantRefill) return;
    if (blockedUntil > clock()) {
      schedule(debounceMs);
      return;
    }
    saving = pending.size > 0;
    emit();
    try {
      await savePending();
      saving = false;
      await refillNow();
      failure = null;
      delay = retryMs;
      lastSync = new Date(clock()).toISOString();
    } catch (error) {
      fail(error);
    }
    saving = false;
    if (pending.size || wantRefill) {
      // changes made meanwhile, or something failed
      if (failure) {
        clearTimeout(saveTimer);
        saveTimer = null;
        schedule(delay);
        delay = Math.min(delay * 2, 60000);
      } else schedule(wantRefill ? 0 : debounceMs);
    }
    emit();
  }

  // one write at a time
  function serial(job) {
    const result = writes.then(job);
    writes = result.catch(() => {});
    return result;
  }

  function flush() {
    if (!connected) return Promise.resolve();
    clearTimeout(saveTimer);
    saveTimer = null;
    return serial(saveAll);
  }

  async function poll() {
    if (blockedUntil > clock()) return;
    const version = queueVersion;
    const slow = clock() - lastSlow >= SLOW_MS;
    try {
      const data = await backend.poll(slow);
      if (version !== queueVersion) delete data.queue; // older than what was just written
      apply(data);
      if (slow) lastSlow = clock();
      lastSync = new Date(clock()).toISOString();
      const wasOffline = failure?.code === "offline";
      if (!pending.size && !wantRefill) failure = null;
      // a list that is short (marked elsewhere, firms handed back, a day passed) is filled up
      if (person && !wantRefill && !refillRunning && refilled(queue, person) !== queue) wantRefill = "auto";
      if (wantRefill || (wasOffline && pending.size)) await flush();
    } catch (error) {
      fail(error);
    }
    emit();
  }

  function refresh() {
    if (!connected || closed) return Promise.resolve();
    refreshing ??= poll().finally(() => { refreshing = null; });
    return refreshing;
  }

  function startPolling() {
    clearTimeout(pollTimer);
    if (closed || !pollMs) return;
    pollTimer = setTimeout(async () => {
      if (doc?.visibilityState !== "hidden") await refresh();
      startPolling();
    }, pollMs);
  }

  function listen(target, type, fn) {
    if (!target?.addEventListener) return;
    target.addEventListener(type, fn);
    detach.push(() => target.removeEventListener(type, fn));
  }

  function need(forPerson = true) {
    if (!connected) throw new StoreError("offline", "Not connected yet.");
    if (forPerson && !(person && queue.people[person])) throw new StoreError("bad_data", "Join with your name first.");
  }

  // Only whoever holds a firm may mark it (and whoever marked it may correct that).
  function mine(leadId) {
    need();
    if (!leads.some((l) => l.id === leadId)) throw new StoreError("bad_data", "Unknown company.");
    if (queue.claims[leadId]?.by === person) return;
    const { entries } = view();
    const entry = Object.hasOwn(entries, leadId) ? entries[leadId] : null;
    if (!(entry?.labels.length && entry.by === person)) throw new StoreError("not_yours", "This firm is not on your list.");
  }

  function change(patch) {
    pending.set(person, mergeFiles(pending.get(person) ?? emptyFile(person), patch, clock()));
    keep(person);
    emit();
    schedule(debounceMs);
  }

  // The current entry of a lead and a time strictly after it, so that a slow clock cannot lose an edit.
  function current(leadId) {
    keep(person);
    const entries = view().entries;
    const entry = Object.hasOwn(entries, leadId) ? entries[leadId] : null;
    const at = Math.max(clock(), entry ? Date.parse(entry.updated_at) + 1 : 0);
    return { entry, updated_at: new Date(at).toISOString() };
  }

  function editEntry(leadId, entry) {
    change({ ...emptyFile(person), entries: { [leadId]: entry } });
  }

  // continue as somebody already in the queue
  async function become(id) {
    person = id;
    keep(id);
    wantRefill = "explicit";
    emit();
    await flush();
  }

  return {
    async connect(personId) {
      clearTimeout(saveTimer);
      clearTimeout(pollTimer);
      saveTimer = pollTimer = null;
      detach.forEach((off) => off());
      detach = [];
      closed = false;
      backend = mode === "demo" ? demoBackend()
        : mode === "local" ? localBackend({ storage, fetch: options.fetch, leadsUrl: options.leadsUrl, locks: options.locks })
          : githubBackend(options);
      apply(await backend.load());
      connected = true;
      lastSlow = clock();
      lastSync = new Date(clock()).toISOString();
      failure = null;
      person = null;
      // also what could not be saved before the page was closed
      const prefix = pendingKey("");
      const waiting = [];
      for (let i = 0; i < storage.length; i += 1) {
        const key = storage.key(i);
        if (key?.startsWith(prefix) && isPersonId(key.slice(prefix.length))) waiting.push(key.slice(prefix.length));
      }
      waiting.forEach((p) => keep(p));
      const wake = () => { blockedUntil = 0; delay = retryMs; flush().then(refresh); };
      listen(win, "online", wake);
      listen(win, "focus", () => refresh());
      listen(win, "offline", () => { fail(new StoreError("offline", "You are offline.")); emit(); });
      listen(win, "storage", (event) => {
        if (!event.key?.startsWith(PREFIX)) return;
        if (person) keep(person);
        if (mode === "local") refresh();
        emit();
      });
      listen(doc, "visibilitychange", () => { if (doc.visibilityState !== "hidden") refresh(); });
      startPolling();
      if (personId && queue.people[personId]) await become(personId);
      else {
        emit();
        if (pending.size) await flush();
      }
    },
    snapshot,
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    findPeople(name) {
      const wanted = cleanName(name).toLocaleLowerCase();
      return Object.entries(queue.people).filter(([, p]) => p.name.toLocaleLowerCase() === wanted)
        .map(([id, p]) => ({ id, name: p.name, joined_at: p.joined_at }));
    },
    async join(name) {
      need(false);
      const wanted = typeof name === "string" ? name.trim() : "";
      if (!wanted || wanted.length > NAME_MAX) throw new StoreError("bad_data", `Enter a name of 1 to ${NAME_MAX} characters.`);
      return serial(async () => {
        // the same id when an earlier try may have got through without an answer
        const before = parseJson(storage.getItem(joinKey));
        const id = before?.name === wanted && isPersonId(before.id) ? before.id : newPersonId();
        storage.setItem(joinKey, JSON.stringify({ id, name: wanted }));
        await changeQueue((remote) => claim(remote.people[id] ? remote : {
          ...remote, people: { ...remote.people, [id]: { name: wanted, joined_at: new Date(clock()).toISOString() } },
        }, id));
        storage.removeItem(joinKey);
        person = id;
        wantRefill = false;
        failure = null;
        emit();
        return id;
      });
    },
    async resume(personId) {
      need(false);
      if (!queue.people[personId]) await refresh();
      if (!queue.people[personId]) throw new StoreError("bad_data", "That name is not in the list any more.");
      storage.removeItem(joinKey);
      await become(personId);
    },
    async handBack() {
      need();
      const who = person;
      await serial(async () => {
        await savePending();
        const { queue: ignored, ...data } = await backend.poll(false);
        apply(data);
        await changeQueue((remote) => {
          const next = release(remote, view(remote).entries, who);
          const me = next.people[who];
          if (!me || (next === remote && me.paused)) return next;
          return { ...next, people: { ...next.people, [who]: { ...me, paused: true } } };
        });
        wantRefill = false;
        emit();
      });
    },
    setLabels(leadId, labels) {
      mine(leadId);
      const { entry, updated_at } = current(leadId);
      const next = cleanLabels(labels);
      if ((entry?.labels ?? []).join() === next.join()) return;
      wantRefill = "explicit";
      editEntry(leadId, { labels: next, note: entry?.note ?? "", updated_at, by: person });
      flush(); // at once: the others should see it, and the next firm is waiting
    },
    setNote(leadId, value) {
      mine(leadId);
      const { entry, updated_at } = current(leadId);
      const note = String(value ?? "").slice(0, NOTE_MAX);
      if ((entry?.note ?? "") === note) return;
      // a note does not move the credit for the labels
      editEntry(leadId, { labels: entry?.labels ?? [], note, updated_at, by: entry?.labels.length ? entry.by : person });
    },
    markOpened(leadId) {
      mine(leadId);
      const at = new Date(clock()).toISOString();
      change({ ...emptyFile(person), opened: [{ lead: leadId, at }], working_on: { lead: leadId, at } });
    },
    exportCsv() {
      const state = view();
      const rows = [["id", "name", "labels", "note", "by", "updated_at"]];
      for (const l of leads) {
        const e = Object.hasOwn(state.entries, l.id) ? state.entries[l.id] : null;
        rows.push([l.id, l.name, e?.labels.join(";") ?? "", e?.note ?? "", e ? state.peopleById[e.by]?.name ?? e.by : "", e?.updated_at ?? ""]);
      }
      return `${rows.map((r) => r.map(csvCell).join(",")).join("\r\n")}\r\n`;
    },
    refresh,
    flush,
    close() {
      closed = true;
      connected = false;
      clearTimeout(saveTimer);
      clearTimeout(pollTimer);
      saveTimer = pollTimer = null;
      detach.forEach((off) => off());
      detach = [];
      listeners.clear();
    },
  };
}
