import { LABELS, toggleLabel, myList, doneBy, progress, openedLastHour } from "./model.js";
import { createStore } from "./store.js";
import { loadSession, saveSession, clearSession, inviteLink } from "./session.js";
import { h, icon, announce } from "./ui/dom.js";
import { createCard } from "./ui/card.js";
import { createMyList, createAllList } from "./ui/list.js";
import { createProgress } from "./ui/progress.js";
import { helpDialog, inviteDialog, menuDialog, navButton } from "./ui/dialogs.js";
import { renderConnect, renderName, errorText } from "./ui/start.js";

const $ = (id) => document.getElementById(id);
const main = $("main");
const NO_ENTRY = Object.freeze({ labels: [], note: "" });

let app = null; // everything that belongs to one joined person
let pendingStore = null; // loaded, waiting for a name

const entryOf = (state, id) => (Object.hasOwn(state.entries, id) ? state.entries[id] : NO_ENTRY);
const claimOf = (state, id) => (Object.hasOwn(state.claims, id) ? state.claims[id] : null);

// ---------- start and sign out ----------

async function open(config) {
  const store = createStore(config.mode === "github"
    ? { mode: "github", repo: config.repo, token: config.token } : { mode: config.mode });
  try {
    await store.connect(config.person || undefined);
  } catch (error) {
    store.close();
    throw error;
  }
  const session = { mode: config.mode, repo: config.repo, token: config.token, remember: !!config.remember,
    person: store.snapshot().person?.id ?? null };
  saveSession(session); // at once: an invite link has already left the address bar
  if (session.person) {
    buildApp(store, session);
    return;
  }
  pendingStore = store;
  const enter = (id, remember) => {
    pendingStore = null;
    Object.assign(session, { person: id, remember: session.mode === "github" && remember });
    saveSession(session);
    buildApp(store, session);
  };
  header();
  main.replaceChildren(renderName({
    mode: session.mode,
    remember: session.remember,
    find: (name) => store.findPeople(name),
    onJoin: async (name, remember) => enter(await store.join(name), remember),
    onResume: async (id, remember) => { await store.resume(id); enter(id, remember); },
  }));
  $("name").focus();
}

function header() {
  $("topnav").replaceChildren(h("a", { class: "btn", href: "guide.html", target: "register-guide" }, icon("book"), "Guide"));
}

function showConnect(message = "", repo = "") {
  if (app) {
    app.unsubscribe();
    clearInterval(app.timer);
    app.store.close();
    app = null;
  }
  pendingStore?.close();
  pendingStore = null;
  document.querySelectorAll("dialog").forEach((d) => d.remove());
  $("sync").hidden = true;
  $("sync-help").hidden = true;
  header();
  main.replaceChildren(renderConnect({ repo, message, onConnect: open }));
}

// ---------- joined ----------

function buildApp(store, session) {
  app = { store, session, currentId: null, undo: [], shown: null };
  const card = createCard({
    toggle, next: nextFirm, undo,
    note: (id, text) => write(() => app.store.setNote(id, text)),
    opened: (id) => write(() => app.store.markOpened(id)),
  });
  const pick = (id) => { app.currentId = id; render(); card.focus(); };
  const yours = createMyList(pick, async () => {
    try {
      await app.store.resume(app.session.person); // coming back ends the pause after handing back
      render();
    } catch (error) {
      app.card.fail(errorText(error));
      announce(errorText(error));
    }
  });
  const all = createAllList(pick);
  const panel = createProgress();
  Object.assign(app, { card, yours, all, panel });
  main.replaceChildren(h("div", { class: "layout" }, panel.el, card.el, yours.el, all.el));

  app.youText = h("span", {});
  app.youButton = h("button", { type: "button", onclick: openMenu }, icon("person"), app.youText);
  app.folder = h("a", { class: "btn folder", target: "_blank", rel: "noopener noreferrer", hidden: true }, icon("upload"), h("span", {}, "Upload folder"));
  $("topnav").replaceChildren(
    h("a", { class: "btn", href: "guide.html", target: "register-guide" }, icon("book"), h("span", {}, "Guide")),
    app.folder,
    session.mode === "github" ? navButton("link", "Invite", () => inviteDialog(inviteLink(app.session))) : "",
    Object.assign(navButton("download", "Export CSV", exportCsv), { className: "export" }),
    app.youButton,
    Object.assign(navButton("help", "Keys", helpDialog), { className: "keys" }));

  app.unsubscribe = store.subscribe((snap) => render(snap));
  app.timer = setInterval(() => render(), 30000); // the last hour ages on its own
  render();
}

// Runs a change and shows why when the store refuses it.
function write(change) {
  try {
    change();
    return true;
  } catch (error) {
    app.card.fail(errorText(error));
    return false;
  }
}

function render(snap = app?.store.snapshot()) {
  if (!app || !snap.person) return;
  const { leads, state, person, sync } = snap;
  renderSync(sync);
  app.youText.textContent = person.name;
  app.youButton.setAttribute("aria-label", `${person.name}: hand back firms or sign out`);

  const byId = new Map(leads.map((l) => [l.id, l]));
  const openFirms = myList(leads, state, person.id);
  const doneFirms = doneBy(leads, state, person.id);
  // The card only ever shows a firm of mine.
  if (!byId.has(app.currentId) || claimOf(state, app.currentId)?.by !== person.id) app.currentId = openFirms[0]?.id ?? null;

  const counts = progress(leads, state, person.id);
  const allDone = counts.total > 0 && counts.done === counts.total;
  let message = "";
  const paused = !allDone && !!state.peopleById[person.id]?.paused;
  if (allDone) message = "All firms are done. Thank you.";
  else if (paused) message = "You handed your open firms back.";
  else if (snap.refilling) message = "Getting your next firm…";
  else if (openFirms.length < 10 && sync.status === "offline") message = "New firms appear when you are back online.";
  else if (openFirms.length < 10 && !counts.free) message = "No free firms left. Finish the ones on your list.";

  const lead = byId.get(app.currentId) ?? null;
  app.folder.hidden = !state.uploadUrl;
  if (state.uploadUrl) app.folder.href = state.uploadUrl;
  else app.folder.removeAttribute("href");
  app.card.update({
    lead,
    total: leads.length,
    entry: lead ? entryOf(state, lead.id) : NO_ENTRY,
    uploadUrl: state.uploadUrl,
    canUndo: app.undo.length > 0,
    emptyTitle: allDone ? "All firms are done. Thank you." : "No firm on your list",
    emptyText: allDone ? "" : message || "New firms appear here as soon as they are yours.",
  });

  const item = (l) => ({ lead: l, labels: entryOf(state, l.id).labels, note: entryOf(state, l.id).note, current: l.id === app.currentId });
  // Highlight and announce only what arrives after the first list.
  const ids = openFirms.map((l) => l.id);
  const fresh = new Set(app.shown ? openFirms.filter((l) => !app.shown.has(l.id)).map((l) => l.id) : []);
  if (ids.length) app.shown = new Set([...(app.shown ?? []), ...ids, ...doneFirms.map((l) => l.id)]);
  app.yours.update({ openItems: openFirms.map(item), doneItems: doneFirms.map(item), message, fresh, paused });
  if (fresh.size) announce(`New on your list: ${[...fresh].map((id) => byId.get(id).name).join(", ")}`);

  app.all.update(leads.map((l) => {
    const { labels } = entryOf(state, l.id);
    const claim = claimOf(state, l.id);
    const who = claim && (claim.by === person.id ? "you" : state.peopleById[claim.by]?.name || "a teammate");
    const [kind, status] = labels.length
      ? ["done", `Done: ${labels.map((id) => LABELS.find((x) => x.id === id)?.short).join(", ")}`]
      : claim ? ["progress", `In progress: ${who}`] : ["free", "Free"];
    return { lead: l, kind, status, own: claim?.by === person.id };
  }));
  app.panel.update(counts, openedLastHour(state, person.id));
}

function toggle(id, labelId) {
  const before = [...entryOf(app.store.snapshot().state, id).labels];
  const after = toggleLabel(before, labelId);
  app.undo.push({ id, labels: before });
  if (!write(() => app.store.setLabels(id, after))) app.undo.pop();
  render();
  const title = LABELS.find((l) => l.id === labelId).title;
  announce(after.includes(labelId) ? `Ticked: ${title}` : `Removed: ${title}`);
}

function undo() {
  const last = app.undo.pop();
  if (!last) return;
  app.currentId = last.id;
  render();
  if (write(() => app.store.setLabels(last.id, last.labels))) announce("Last label change undone.");
  render();
}

// The next of my open firms after the current one; after a finished firm, the top of the list.
function nextFirm() {
  const { leads, state, person } = app.store.snapshot();
  const open = myList(leads, state, person.id);
  const at = open.findIndex((l) => l.id === app.currentId);
  const next = open[(at + 1) % (open.length || 1)];
  if (!next || next.id === app.currentId) {
    announce("There is no other open firm on your list.");
    return;
  }
  app.currentId = next.id;
  render();
  app.card.focus();
  announce(`Next firm: ${next.name}`);
}

// ---------- header ----------

function renderSync(sync) {
  const n = sync.pending || 0;
  const waiting = n ? `, ${n} ${n === 1 ? "change" : "changes"} waiting` : "";
  const [iconName, text] = {
    saved: ["ok", app.session.mode === "demo" ? "Demo, not kept" : "Saved"],
    saving: ["sync", `Saving${waiting}`],
    offline: ["offline", `Offline${waiting}`],
    error: ["warn", `Not saved${waiting}`],
  }[sync.status];
  const el = $("sync");
  el.hidden = false;
  if (el.textContent !== text || el.dataset.status !== sync.status) {
    el.dataset.status = sync.status;
    el.replaceChildren(icon(iconName), text);
  }
  const advice = sync.status === "error"
    ? `${sync.message ? `${sync.message} ` : ""}Your ticks are kept in this browser. Reload the page. If this stays, ask for a new invite link.`
    : sync.status === "offline" ? "You are offline. Keep working on your list: changes are sent when the connection is back." : "";
  const help = $("sync-help");
  help.hidden = !advice;
  if (help.textContent !== advice) {
    help.replaceChildren(h("p", { class: `note-box ${sync.status === "error" ? "bad" : "warn"}` }, advice));
  }
}

function openMenu() {
  const { person, sync } = app.store.snapshot();
  menuDialog({
    name: person.name,
    mode: app.session.mode,
    pending: sync.pending,
    onHandBack: async () => {
      await app.store.handBack();
      app.undo = [];
      render();
      announce("Your open firms are handed back.");
    },
    onSignOut: () => { const { repo } = app.session; clearSession(); showConnect("", repo); },
  });
}

function exportCsv() {
  const csv = app.store.exportCsv().replace(/^\ufeff/, "");
  const url = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }));
  const a = h("a", { href: url, download: `register-lookup-${new Date().toISOString().slice(0, 10)}.csv` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  announce("CSV file downloaded.");
}

document.addEventListener("keydown", (event) => {
  if (!app || event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
  if (event.target.closest?.("input, textarea, select, [contenteditable]") || document.querySelector("dialog[open]")) return;
  const key = event.key.toLowerCase();
  const label = LABELS[Number(key) - 1];
  if (key === "?") helpDialog();
  else if (key === "n") nextFirm();
  else if (key === "c") app.card.copyNumber();
  else if (label && app.currentId) toggle(app.currentId, label.id);
  else return;
  event.preventDefault();
});

// An invite link pasted into an open tab only changes the hash.
addEventListener("hashchange", () => { if (new URLSearchParams(location.hash.slice(1)).has("key")) location.reload(); });

const saved = loadSession();
if (saved.mode === "demo" || saved.mode === "local" || (saved.mode === "github" && saved.repo && saved.token)) {
  main.replaceChildren(h("p", { class: "start" }, "Loading the list…"));
  open(saved).catch((error) => showConnect(errorText(error), saved.repo));
} else {
  showConnect("", saved.repo);
}
