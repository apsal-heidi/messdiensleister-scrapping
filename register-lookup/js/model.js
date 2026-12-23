// Pure rules shared by the store and the UI: labels, validation, merging and the queue. No DOM, no network.

export const LABELS = [
  { id: "shareholders", title: "Downloaded shareholder file", short: "Shareholders" },
  { id: "balance", title: "Downloaded balance sheet", short: "Balance sheet" },
  { id: "not_found", title: "Not found", short: "Not found" },
  { id: "no_files", title: "No files", short: "No files" },
];
export const BATCH = 10;
export const NOTE_MAX = 300;
export const NAME_MAX = 40;
export const OPENED_KEEP_MS = 2 * 3600e3;
export const WORKING_MS = 15 * 60e3;
export const ABANDONED_MS = 24 * 3600e3;

const LABEL_IDS = LABELS.map((l) => l.id);
const ALONE = ["not_found", "no_files"];
const FOLDER_PATH = /^\/drive\/(?:u\/\d+\/)?folders\/[A-Za-z0-9_-]{5,}\/?$/;

export const isPersonId = (id) => typeof id === "string" && /^p\d{8,15}$/.test(id);
export const isLeadId = (id) =>
  typeof id === "string" && /^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$/.test(id) && !(id in Object.prototype);
const isObject = (x) => x !== null && typeof x === "object" && !Array.isArray(x);
const isTime = (s) => typeof s === "string" && s.length <= 40 && Number.isFinite(Date.parse(s));

// The link in normal form, or null when it is not an https Google Drive folder link.
export function cleanUploadUrl(value) {
  if (typeof value !== "string" || value.length > 500) return null;
  let url;
  try { url = new URL(value.trim()); } catch { return null; }
  const ok = url.protocol === "https:" && url.hostname === "drive.google.com" && !url.port && !url.username
    && !url.password && FOLDER_PATH.test(url.pathname);
  return ok ? url.href : null;
}

// Known labels only, in LABELS order; downloads win over the stand-alone ones.
export function cleanLabels(labels) {
  const have = LABEL_IDS.filter((id) => Array.isArray(labels) && labels.includes(id));
  const downloads = have.filter((id) => !ALONE.includes(id));
  return downloads.length ? downloads : have.slice(0, 1);
}

export function toggleLabel(labels, id) {
  const have = cleanLabels(labels);
  if (!LABEL_IDS.includes(id)) return have;
  if (have.includes(id)) return have.filter((x) => x !== id);
  if (ALONE.includes(id)) return [id];
  return cleanLabels([...have.filter((x) => !ALONE.includes(x)), id]);
}

export function cleanName(name) {
  return typeof name === "string" ? name.trim().slice(0, NAME_MAX).trim() : "";
}

// What the site reads of settings.json.
export function cleanSettings(raw) {
  return { upload_url: cleanUploadUrl(raw?.upload_url) };
}

export function cleanEntry(raw, owner) {
  if (!isObject(raw) || !isTime(raw.updated_at) || !Array.isArray(raw.labels)) return null;
  const by = isPersonId(raw.by) ? raw.by : owner;
  if (!isPersonId(by)) return null;
  const note = typeof raw.note === "string" ? raw.note.slice(0, NOTE_MAX) : "";
  return { labels: cleanLabels(raw.labels), note, updated_at: raw.updated_at, by };
}

export function emptyFile(person) {
  return { person, entries: {}, opened: [], working_on: null };
}

// A progress file with every bad part dropped.
export function cleanFile(raw, person) {
  const out = emptyFile(isPersonId(person) ? person : isPersonId(raw?.person) ? raw.person : null);
  if (!isObject(raw) || !out.person) return out;
  if (isObject(raw.entries)) {
    for (const [lead, value] of Object.entries(raw.entries)) {
      const entry = isLeadId(lead) && cleanEntry(value, out.person);
      if (entry) out.entries[lead] = entry;
    }
  }
  if (Array.isArray(raw.opened)) {
    out.opened = raw.opened.filter((o) => isObject(o) && isLeadId(o.lead) && isTime(o.at))
      .map((o) => ({ lead: o.lead, at: o.at }));
  }
  const w = raw.working_on;
  if (isObject(w) && isLeadId(w.lead) && isTime(w.at)) out.working_on = { lead: w.lead, at: w.at };
  return out;
}

// The newer of two entries; ties are settled the same way whichever comes first.
export function newerEntry(a, b) {
  if (!a) return b;
  if (!b) return a;
  const d = Date.parse(a.updated_at) - Date.parse(b.updated_at);
  if (d) return d > 0 ? a : b;
  const key = (e) => JSON.stringify([e.by, e.labels, e.note]);
  return key(a) >= key(b) ? a : b;
}

// Two versions of one person's file: newest entry per lead, union of opened, newest working_on.
export function mergeFiles(a, b, now = Date.now()) {
  const out = emptyFile(a.person ?? b.person);
  for (const file of [a, b]) {
    for (const [lead, entry] of Object.entries(file.entries)) {
      out.entries[lead] = newerEntry(Object.hasOwn(out.entries, lead) ? out.entries[lead] : null, entry);
    }
  }
  const opened = new Map();
  for (const o of [...a.opened, ...b.opened]) {
    if (now - Date.parse(o.at) <= OPENED_KEEP_MS) opened.set(`${o.lead} ${o.at}`, o);
  }
  out.opened = [...opened.values()].sort((x, y) => Date.parse(x.at) - Date.parse(y.at) || x.lead.localeCompare(y.lead));
  const [x, y] = [a.working_on, b.working_on];
  out.working_on = !x ? y : !y ? x : Date.parse(x.at) >= Date.parse(y.at) ? x : y;
  return out;
}

export function emptyQueue() {
  return { version: 2, people: {}, claims: {} };
}

// The queue decides who holds which firm, so it is all or nothing: null when anything in it is not understood.
export function cleanQueue(raw) {
  if (!isObject(raw) || raw.version !== 2 || !isObject(raw.people) || !isObject(raw.claims)) return null;
  const out = emptyQueue();
  for (const [id, p] of Object.entries(raw.people)) {
    if (!isPersonId(id) || !isObject(p) || !cleanName(p.name) || !isTime(p.joined_at)) return null;
    out.people[id] = { name: cleanName(p.name), joined_at: p.joined_at, ...(p.paused === true && { paused: true }) };
  }
  for (const [lead, c] of Object.entries(raw.claims)) {
    if (!isLeadId(lead) || !isObject(c) || !isPersonId(c.by) || !isTime(c.at)) return null;
    out.claims[lead] = { by: c.by, at: c.at };
  }
  return out;
}

export function mergeState(settings, progressFiles, queue, now = Date.now()) {
  const files = new Map();
  for (const raw of Array.isArray(progressFiles) ? progressFiles : []) {
    const file = cleanFile(raw);
    if (!file.person) continue;
    files.set(file.person, mergeFiles(files.get(file.person) ?? emptyFile(file.person), file, now));
  }
  const entries = {};
  const opened = [];
  const workingOn = {};
  const activity = {}; // personId -> time of the last thing they did, in ms
  const active = (person, at) => { activity[person] = Math.max(activity[person] ?? 0, Date.parse(at)); };
  for (const [person, file] of files) {
    for (const [lead, entry] of Object.entries(file.entries)) {
      entries[lead] = newerEntry(Object.hasOwn(entries, lead) ? entries[lead] : null, entry);
      active(person, entry.updated_at);
    }
    for (const o of file.opened) {
      opened.push({ lead: o.lead, at: o.at, by: person });
      active(person, o.at);
    }
    if (file.working_on) active(person, file.working_on.at);
  }
  opened.sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || a.by.localeCompare(b.by));
  for (const [person, { working_on: w }] of files) {
    if (!w || now - Date.parse(w.at) > WORKING_MS) continue;
    const e = Object.hasOwn(entries, w.lead) ? entries[w.lead] : null;
    // labelled after it was opened: no longer being worked on
    if (e && e.by === person && e.labels.length && Date.parse(e.updated_at) >= Date.parse(w.at)) continue;
    workingOn[person] = { lead: w.lead, at: w.at };
  }
  const clean = cleanQueue(queue) ?? emptyQueue();
  return {
    entries, opened, workingOn, activity, claims: clean.claims, peopleById: clean.people,
    uploadUrl: cleanSettings(settings).upload_url,
  };
}

/* ---------- the queue: who holds which firm ---------- */

const entryOf = (entries, id) => (Object.hasOwn(entries, id) ? entries[id] : null);
const isDone = (entries, id) => !!entryOf(entries, id)?.labels.length;

// The person's claimed firms without a label, in claim order.
function openOf(leads, claims, entries, personId) {
  return leads.filter((l) => claims[l.id]?.by === personId && !isDone(entries, l.id))
    .sort((a, b) => Date.parse(claims[a.id].at) - Date.parse(claims[b.id].at) || a.rank - b.rank);
}

// Fills the person's list up to BATCH open firms. Returns the same object when nothing changes.
// `activity` (from mergeState) says when others last did something; it decides which lists are abandoned.
export function refill(queue, entries, leads, personId, now = Date.now(), activity = {}) {
  const person = queue.people[personId];
  if (!person || person.paused) return queue;
  const mine = openOf(leads, queue.claims, entries, personId);
  let need = BATCH - mine.length;
  if (need <= 0) return queue;
  const ranked = [...leads].sort((a, b) => a.rank - b.rank);
  const take = ranked.filter((l) => !queue.claims[l.id] && !isDone(entries, l.id)).slice(0, need);
  need -= take.length;
  if (need > 0) {
    // only now: firms of people who have done nothing for a day
    const seen = { ...activity };
    const at = (id, time) => { seen[id] = Math.max(seen[id] ?? 0, Date.parse(time)); };
    for (const [id, p] of Object.entries(queue.people)) at(id, p.joined_at);
    for (const c of Object.values(queue.claims)) at(c.by, c.at);
    for (const e of Object.values(entries)) at(e.by, e.updated_at);
    take.push(...ranked.filter((l) => {
      const c = queue.claims[l.id];
      return c && c.by !== personId && !isDone(entries, l.id) && now - (seen[c.by] ?? 0) > ABANDONED_MS;
    }).slice(0, need));
  }
  if (!take.length) return queue;
  // after everything already on the list, whatever this computer's clock says
  const last = Math.max(0, ...mine.map((l) => Date.parse(queue.claims[l.id].at)));
  const at = new Date(Math.max(now, last + 1)).toISOString();
  const claims = { ...queue.claims };
  for (const lead of take) claims[lead.id] = { by: personId, at };
  return { ...queue, claims };
}

// Gives back the person's open firms, except those with a note.
export function release(queue, entries, personId) {
  const drop = Object.keys(queue.claims).filter((id) =>
    queue.claims[id].by === personId && !isDone(entries, id) && !entryOf(entries, id)?.note);
  if (!drop.length) return queue;
  const claims = { ...queue.claims };
  for (const id of drop) delete claims[id];
  return { ...queue, claims };
}

export function myList(leads, state, personId) {
  return openOf(leads, state.claims, state.entries, personId);
}

// The firms this person marked, latest first.
export function doneBy(leads, state, personId) {
  return leads.filter((l) => isDone(state.entries, l.id) && state.entries[l.id].by === personId)
    .sort((a, b) => Date.parse(state.entries[b.id].updated_at) - Date.parse(state.entries[a.id].updated_at));
}

export function progress(leads, state, personId) {
  return {
    total: leads.length,
    done: leads.filter((l) => isDone(state.entries, l.id)).length,
    mine: { done: doneBy(leads, state, personId).length, open: myList(leads, state, personId).length },
    free: leads.filter((l) => !state.claims[l.id] && !isDone(state.entries, l.id)).length,
  };
}

export function openedLastHour(state, personId, now = Date.now()) {
  return state.opened.filter((o) => o.by === personId && now - Date.parse(o.at) <= 3600e3).length;
}
