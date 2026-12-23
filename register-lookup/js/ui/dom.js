// Small DOM helpers. Data only ever goes in through text nodes and properties.
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key in el && !key.startsWith("aria") && key !== "list" && key !== "role") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

const PATHS = {
  copy: "M9 9h11v11H9z M5 15H4V4h11v1",
  check: "M4 12.5l5 5L20 6.5",
  external: "M14 4h6v6 M20 4l-9 9 M18 14v6H4V6h6",
  book: "M12 6c-2-1.5-5-2-8-1v14c3-1 6-.5 8 1 2-1.5 5-2 8-1V5c-3-1-6-.5-8 1z M12 6v14",
  link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1.5 1.5 M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1.5-1.5",
  person: "M12 12a4 4 0 100-8 4 4 0 000 8z M4 21c0-4 3.5-6 8-6s8 2 8 6",
  download: "M12 4v11 M7 11l5 5 5-5 M5 20h14",
  upload: "M12 16V5 M7 9l5-5 5 5 M5 20h14",
  help: "M12 21a9 9 0 100-18 9 9 0 000 18z M9.5 9.5a2.5 2.5 0 113.5 2.3c-.8.4-1 1-1 1.7 M12 17h.01",
  undo: "M9 7L4 12l5 5 M4 12h10a6 6 0 016 6",
  next: "M5 12h14 M13 6l6 6-6 6",
  ok: "M12 21a9 9 0 100-18 9 9 0 000 18z M8 12.5l3 3 5-6",
  sync: "M5 9a7.5 7.5 0 0113-2l2 2 M20 4v5h-5 M19 15a7.5 7.5 0 01-13 2l-2-2 M4 20v-5h5",
  offline: "M7 18h10a4 4 0 001-7.9 M15 7.5A6 6 0 006.5 11 3.5 3.5 0 007 18 M4 4l16 16",
  warn: "M12 4l9 16H3z M12 10v4 M12 17h.01",
};

export function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", PATHS[name]);
  svg.append(path);
  return svg;
}

export function announce(text) {
  const live = document.getElementById("live");
  live.textContent = "";
  requestAnimationFrame(() => { live.textContent = text; });
}

async function writeClipboard(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = h("textarea", { value: text, class: "sr-only" });
    document.body.append(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}

// A button that copies getText() and says so for two seconds.
export function copyButton(what, getText) {
  const label = h("span", {}, "Copy");
  const button = h("button", { type: "button", class: "copy", "aria-label": `Copy ${what}` }, icon("copy"), label);
  let timer;
  button.reset = () => {
    clearTimeout(timer);
    button.classList.remove("copied");
    label.textContent = "Copy";
    button.firstChild.replaceWith(icon("copy"));
  };
  button.addEventListener("click", async () => {
    const text = getText();
    const ok = await writeClipboard(text);
    clearTimeout(timer);
    button.classList.toggle("copied", ok);
    label.textContent = ok ? "Copied" : "Failed";
    button.firstChild.replaceWith(icon(ok ? "check" : "warn"));
    announce(ok ? `Copied ${what}: ${text}` : "Copying failed. Select the text and copy it yourself.");
    timer = setTimeout(button.reset, 2000);
  });
  return button;
}

// Modal <dialog>, removed from the page when closed.
export function openDialog(title, ...content) {
  const id = `dlg-${Math.random().toString(36).slice(2, 8)}`;
  const dialog = h("dialog", { "aria-labelledby": id }, h("h2", { id }, title), ...content);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

export const registerText = (r) => (r ? [r.type, r.number, r.suffix].filter(Boolean).join(" ") : "No number");
