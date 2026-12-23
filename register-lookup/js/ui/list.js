import { LABELS } from "../model.js";
import { h, icon, registerText } from "./dom.js";

const nameCell = (lead) => h("span", { class: "name" }, lead.name,
  lead.also_ad ? h("span", { class: "ad-mark", title: "Also download AD" }, "+ AD") : "");
const shortLabel = (id) => LABELS.find((l) => l.id === id)?.short || id;

// Keeps one <li> per firm, so only a firm that is really new gets the highlight.
function syncRows(ul, items, onPick, fresh) {
  const old = new Map([...ul.children].map((li) => [li.dataset.id, li]));
  const keep = new Set(items.map((i) => i.lead.id));
  for (const [id, li] of old) if (!keep.has(id)) li.remove();
  items.forEach((item, index) => {
    const { lead, current, labels, note } = item;
    let li = old.get(lead.id);
    if (!li) {
      li = h("li", { class: fresh?.has(lead.id) ? "fresh" : null, "data-id": lead.id },
        h("button", { type: "button", class: "row", onclick: () => onPick(lead.id) }));
    }
    const button = li.firstChild;
    const signature = JSON.stringify([lead.name, lead.city, labels, note]);
    if (button.dataset.signature !== signature) {
      button.dataset.signature = signature;
      button.replaceChildren(
        nameCell(lead),
        h("span", { class: "sub" }, [lead.city, registerText(lead.register), lead.court ? `court ${lead.court}` : "court unknown"].filter(Boolean).join(" · ")),
        note ? h("span", { class: "sub" }, `Note: ${note}`) : "",
        labels.length ? h("span", { class: "tags" }, labels.map((id) => h("span", { class: "chip" }, icon("check"), shortLabel(id)))) : "");
    }
    if (current) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
    if (ul.children[index] !== li) ul.insertBefore(li, ul.children[index] || null);
  });
}

export function createMyList(onPick, onRestart) {
  const open = h("ul", { class: "rows" });
  const status = h("p", { class: "note-box", hidden: true });
  const restart = h("button", { type: "button", hidden: true, onclick: () => onRestart() }, "Give me firms again");
  const summary = h("summary", {});
  const done = h("ul", { class: "rows" });
  const doneBox = h("details", { class: "done-box" }, summary, done);
  const el = h("section", { class: "panel yours", "aria-labelledby": "yours-h" },
    h("h2", { id: "yours-h" }, "Your list"), open, status, restart, doneBox);

  function update({ openItems, doneItems, message, fresh, paused }) {
    restart.hidden = !paused;
    syncRows(open, openItems, onPick, fresh);
    syncRows(done, doneItems, onPick);
    status.hidden = !message;
    status.textContent = message;
    summary.textContent = `Done by you (${doneItems.length})`;
    doneBox.hidden = !doneItems.length;
  }

  return { el, update };
}

export function createAllList(onPick) {
  let view = null;
  let signature = "";
  const search = h("input", { type: "search", "aria-label": "Search all firms", placeholder: "Search name, city, number or court", autocomplete: "off", oninput: () => render() });
  const filter = h("select", { "aria-label": "Show", onchange: () => render() },
    [["all", "All"], ["free", "Free"], ["progress", "In progress"], ["done", "Done"]].map(([value, text]) => h("option", { value }, text)));
  const count = h("p", { class: "hint", role: "status" });
  const rows = h("ul", { class: "rows" });
  const el = h("section", { class: "panel all", "aria-labelledby": "all-h" },
    h("h2", { id: "all-h" }, "All firms"), h("div", { class: "filters" }, search, filter), count, rows);

  function render() {
    const q = search.value.trim().toLocaleLowerCase("de");
    const shown = view.filter((item) => (filter.value === "all" || item.kind === filter.value)
      && (!q || [item.lead.id, item.lead.name, item.lead.city, item.lead.postcode, item.lead.court, registerText(item.lead.register)]
        .join(" ").toLocaleLowerCase("de").includes(q)));
    const next = JSON.stringify(shown.map((i) => [i.lead.id, i.lead.name, i.status, i.own]));
    if (next === signature) return;
    signature = next;
    const focused = rows.contains(document.activeElement) ? document.activeElement.dataset.id : null;
    count.textContent = `${shown.length} ${shown.length === 1 ? "firm" : "firms"} shown`;
    rows.replaceChildren(...shown.map(({ lead, kind, status, own }) => {
      const content = [
        nameCell(lead),
        h("span", { class: "sub" }, [lead.city, registerText(lead.register)].filter(Boolean).join(" · ")),
        h("span", { class: "tags" }, h("span", { class: `chip ${kind}` }, status))];
      return h("li", {}, own
        ? h("button", { type: "button", class: "row", "data-id": lead.id, onclick: () => onPick(lead.id) }, content)
        : h("div", { class: "row" }, content));
    }));
    if (focused) rows.querySelector(`[data-id="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }

  return { el, update(items) { view = items; render(); } };
}
