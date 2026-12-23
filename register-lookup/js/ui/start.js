import { h, icon } from "./dom.js";

const ERRORS = {
  bad_token: "GitHub did not accept the access key. It may be incomplete or expired. Ask for a new invite link.",
  no_access: "This access key may not use the team data. It needs Contents: Read and write for that one repository.",
  not_found: "GitHub shows no repository with that name to this key. Check the spelling (owner/name).",
  no_leads: "The list of firms is missing (leads.json). Ask the person who set this up to add it.",
  offline: "The data could not be reached. Check your internet connection and try again.",
  bad_data: "A data file cannot be read. Ask the person who set this up to check it.",
  not_yours: "This firm is on someone else's list.",
};
export const errorText = (error) => ERRORS[error?.code] || "Something went wrong. Reload the page and try again.";

const isLocalHost = () => ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);

const problem = (text = "") => h("p", { class: "note-box bad", role: "alert", hidden: !text }, text);
const show = (box, text) => { box.textContent = text; box.hidden = false; };

// Shown only when there is no invite link and no saved access.
export function renderConnect({ repo: savedRepo, message, onConnect }) {
  const error = problem(message);
  const repo = h("input", { id: "repo", type: "text", autocomplete: "off", spellcheck: false, autocapitalize: "off",
    placeholder: "owner/name", value: savedRepo || "" });
  const token = h("input", { id: "token", type: "password", autocomplete: "off", spellcheck: false });
  const remember = h("input", { type: "checkbox" });
  const connect = h("button", { type: "submit", class: "btn-primary" }, "Connect");
  const fail = (text, field) => { show(error, text); field?.focus(); };

  // The CSP has form-action 'none', so the form is only ever handled here.
  const form = h("form", { noValidate: true, onsubmit: async (event) => {
    event.preventDefault();
    error.hidden = true;
    if (!/^[\w.-]+\/[\w.-]+$/.test(repo.value.trim())) return fail("Write the repository as owner/name, with one slash.", repo);
    if (!token.value.trim()) return fail("Paste your token.", token);
    connect.disabled = true;
    try {
      await onConnect({ mode: "github", repo: repo.value.trim(), token: token.value.trim(), remember: remember.checked });
    } catch (e) {
      connect.disabled = false;
      fail(errorText(e), e?.code === "not_found" ? repo : token);
    }
  } },
  h("div", { class: "field" }, h("label", { htmlFor: "repo" }, "Team data repository"), repo),
  h("div", { class: "field" }, h("label", { htmlFor: "token" }, "Your GitHub token"), token,
    h("small", {}, "It works like a password. It is only sent to GitHub.")),
  h("label", { class: "check" }, remember, h("span", {}, "Remember me on this device")),
  h("p", { class: "hint" }, "Do not tick this on a shared computer."),
  error, connect);

  const quick = (mode) => async () => {
    try { await onConnect({ mode }); } catch (e) { fail(errorText(e)); }
  };
  const local = h("button", { type: "button", hidden: true, onclick: quick("local") }, "Work on this computer only");
  // Local data only ever sits next to a copy run on your own computer.
  if (isLocalHost()) {
    fetch("leads.local.json", { cache: "no-store" }).then((r) => { local.hidden = r.status !== 200; }).catch(() => {});
  }

  return h("div", { class: "start" },
    h("h2", {}, "Look up firms together"),
    h("p", {}, "Got an invite link? Just open it, then type your name."),
    h("section", { class: "panel" }, h("h3", {}, "Connect with a token"), form,
      h("details", {},
        h("summary", {}, icon("help"), "How do I get a token?"),
        h("ol", {},
          h("li", {}, "On github.com open ", h("strong", {}, "Settings > Developer settings > Fine-grained tokens"), " and choose “Generate new token”."),
          h("li", {}, "Under “Repository access” pick ", h("strong", {}, "Only select repositories"), " and choose the team data repository."),
          h("li", {}, "Under “Permissions” set ", h("strong", {}, "Contents: Read and write"), "."),
          h("li", {}, "Set an ", h("strong", {}, "expiry"), " date."),
          h("li", {}, "Generate, copy the token at once and paste it above.")))),
    local,
    h("button", { type: "button", class: "link", onclick: quick("demo") }, "Try the demo with invented firms"));
}

// Joining: a name and Start. A name that is already there asks "is that you?".
export function renderName({ mode, remember, find, onJoin, onResume }) {
  const error = problem();
  const name = h("input", { id: "name", type: "text", maxLength: 40, autocomplete: "given-name" });
  const keep = h("input", { type: "checkbox", checked: remember });
  const start = h("button", { type: "submit", class: "btn-primary" }, "Start");
  const ask = h("div", { hidden: true });

  const run = async (job, button) => {
    error.hidden = true;
    button.disabled = true;
    try { await job(); } catch (e) {
      button.disabled = false;
      show(error, errorText(e));
    }
  };

  const form = h("form", { noValidate: true, onsubmit: (event) => {
    event.preventDefault();
    const value = name.value.trim();
    ask.hidden = true;
    if (!value) { show(error, "Type your name first."); name.focus(); return; }
    const match = find(value)[0];
    if (!match) { run(() => onJoin(value, keep.checked), start); return; }
    error.hidden = true;
    const yes = h("button", { type: "button", class: "btn-primary", onclick: () => run(() => onResume(match.id, keep.checked), yes) }, "Yes, continue");
    ask.replaceChildren(
      h("p", { class: "note-box", role: "status" }, `Are you ${match.name} who joined earlier?`),
      h("div", { class: "choices" }, yes, h("button", { type: "button", onclick: () => {
        ask.hidden = true;
        show(error, `Please use a different name, for example ${match.name} and the first letter of your surname.`);
        name.select();
      } }, "No, I am new")));
    ask.hidden = false;
    yes.focus();
  } },
  h("div", { class: "field" }, h("label", { htmlFor: "name" }, "Your name"), name),
  mode === "github" ? h("label", { class: "check" }, keep, h("span", {}, "Remember me on this device (not on a shared computer)")) : null,
  error, start, ask);
  name.addEventListener("input", () => { ask.hidden = true; error.hidden = true; });

  return h("div", { class: "start" },
    h("section", { class: "panel" },
      h("h2", {}, "What is your name?"),
      h("p", {}, "You get 10 firms. When you mark one, the next one appears. Nobody else gets the firms on your list."),
      form),
    h("p", {}, h("a", { href: "guide.html", target: "register-guide" }, "How to download files from handelsregister.de")));
}
