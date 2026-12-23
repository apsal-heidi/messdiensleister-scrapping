import { LABELS } from "../model.js";
import { h, icon, copyButton, announce } from "./dom.js";

const PORTAL = "https://www.handelsregister.de";
const OPEN_TEXT = {
  DK: "In the result row click DK (Dokumente, the documents).",
  AD: "In the result row click AD (aktueller Abdruck, the current extract). It names the owners, so it counts as the shareholder file.",
};

// The working card is built once and then only updated, so focus and typing survive background syncs.
export function createCard(actions) {
  let lead = null;

  const name = h("h2", { class: "firm-name", tabIndex: -1 });
  const addr = h("p", { class: "firm-addr" });
  const meta = h("p", { class: "card-meta" });
  const problem = h("p", { class: "note-box bad", role: "alert", hidden: true });
  const nameCopy = copyButton("firm name", () => lead.name);

  const part = (cls, what, labelText) => {
    const value = h("span", { class: "part-value" });
    const copy = copyButton(what, () => value.textContent);
    const el = h("div", { class: `part ${cls}` }, h("span", { class: "part-label" }, labelText), value, copy);
    return { el, value, copy };
  };
  const type = part("part-type", "register type", "Registerart (register type)");
  const number = part("part-number", "register number", "Registernummer (number)");
  const court = part("part-court", "court", "Registergericht (court)");
  const suffix = h("div", { class: "part part-suffix" });
  const noNumber = h("div", { class: "part part-wide first" },
    h("span", { class: "part-value small" }, "No number: search by firm name and city."));
  const plate = h("div", { class: "plate on-field" }, noNumber, type.el, number.el, suffix, court.el);

  const code = h("span", { class: "doc-code", "aria-hidden": "true" });
  const openText = h("p");
  const alsoCode = h("span", { class: "doc-code extra", "aria-hidden": "true" }, "+ AD");
  const alsoText = h("p", { class: "also-ad" });
  const hint = h("p", { class: "hint" });

  const portal = h("a", { class: "btn btn-primary", href: PORTAL, target: "_blank", rel: "noopener noreferrer",
    onclick: () => actions.opened(lead.id) }, icon("external"), "Open Handelsregister");
  portal.addEventListener("auxclick", (e) => { if (e.button === 1) actions.opened(lead.id); });

  const toggles = LABELS.map((label, i) =>
    h("button", { type: "button", class: "label-btn", "aria-pressed": "false", "aria-keyshortcuts": String(i + 1),
      onclick: () => actions.toggle(lead.id, label.id) },
    h("span", { class: "box" }, icon("check")),
    h("span", { class: "text" }, label.title),
    h("kbd", { "aria-hidden": "true" }, String(i + 1))));

  const uploadLink = h("a", { class: "btn", target: "_blank", rel: "noopener noreferrer" }, icon("upload"), "Open upload folder");
  const upload = h("div", { class: "upload", hidden: true }, uploadLink,
    h("p", { class: "hint" }, "Upload the files first, then tick the download label."));

  const note = h("input", { type: "text", id: "note", maxLength: 300, autocomplete: "off",
    oninput: () => actions.note(lead.id, note.value) });
  const undo = h("button", { type: "button", onclick: () => actions.undo() }, icon("undo"), "Undo last label");
  const next = h("button", { type: "button", class: "btn-dark next", "aria-keyshortcuts": "n",
    onclick: () => actions.next() }, "Next firm", icon("next"));

  const body = h("div", {},
    meta,
    h("div", { class: "card-top" }, h("div", {}, name, addr), nameCopy),
    plate,
    h("div", { class: "open-doc" }, h("div", { class: "codes" }, code, alsoCode), h("div", {}, openText, alsoText, hint)),
    h("div", { class: "portal-row" }, portal,
      h("a", { class: "btn", href: "guide.html", target: "register-guide" }, icon("book"), "How to download")),
    h("div", { class: "next-row" }, next),
    h("fieldset", { class: "labels" }, h("legend", {}, "What did you get?"), toggles),
    upload,
    problem,
    h("div", { class: "field" }, h("label", { htmlFor: "note" }, "Note (optional)"), note),
    h("div", { class: "card-actions" }, undo));

  const emptyText = h("div", {});
  const emptyUndo = h("button", { type: "button", onclick: () => actions.undo() }, icon("undo"), "Undo last label");
  const empty = h("div", { class: "card-empty", hidden: true }, emptyText, emptyUndo);
  const el = h("section", { class: "panel card", "aria-label": "Current firm" }, body, empty);

  function update(view) {
    const changed = (view.lead?.id) !== (lead?.id);
    lead = view.lead;
    body.hidden = !lead;
    empty.hidden = !!lead;
    if (!lead) {
      emptyText.replaceChildren(h("h2", {}, view.emptyTitle), h("p", {}, view.emptyText));
      emptyUndo.hidden = !view.canUndo;
      return;
    }
    const marked = view.entry.labels.length > 0;
    meta.textContent = `${marked ? "Done. Tick more if you got more, or press Next firm." : "On your list."} Priority ${lead.rank} of ${view.total}, ${lead.id}`;
    name.textContent = lead.name;
    addr.textContent = [lead.street, [lead.postcode, lead.city].filter(Boolean).join(" ")].filter(Boolean).join(", ");

    const reg = lead.register;
    noNumber.hidden = !!reg;
    type.el.hidden = number.el.hidden = !reg;
    type.value.textContent = reg ? reg.type : "";
    number.value.textContent = reg ? reg.number : "";
    suffix.hidden = !(reg && reg.suffix);
    if (reg && reg.suffix) suffix.replaceChildren("Suffix ", h("b", {}, reg.suffix), ": not needed in the search.");
    court.value.textContent = lead.court || "Court unknown: search by name";
    court.value.classList.toggle("small", !lead.court);
    court.copy.hidden = !lead.court;

    const open = lead.open === "AD" ? "AD" : "DK";
    code.textContent = open;
    openText.textContent = OPEN_TEXT[open];
    alsoCode.hidden = alsoText.hidden = !lead.also_ad;
    alsoText.textContent = lead.also_ad ? `Also download AD (current extract). We still need: ${lead.also_ad}.` : "";
    hint.textContent = lead.hint || "";
    hint.hidden = !lead.hint;

    toggles.forEach((b, i) => b.setAttribute("aria-pressed", String(view.entry.labels.includes(LABELS[i].id))));
    upload.hidden = !view.uploadUrl;
    if (view.uploadUrl) uploadLink.href = view.uploadUrl;
    else uploadLink.removeAttribute("href");
    undo.disabled = !view.canUndo;

    if (changed) problem.hidden = true;
    if (changed) [nameCopy, type.copy, number.copy, court.copy].forEach((b) => b.reset());
    if (changed || document.activeElement !== note) note.value = view.entry.note || "";
  }

  return {
    el,
    update,
    fail(text) {
      problem.textContent = text;
      problem.hidden = false;
    },
    focus() {
      name.focus({ preventScroll: true });
      el.scrollIntoView({ block: "start" });
    },
    copyNumber() {
      if (lead?.register) number.copy.click();
      else announce("This firm has no register number. Search by name and city.");
    },
  };
}
