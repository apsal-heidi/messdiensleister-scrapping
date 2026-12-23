import { h, announce } from "./dom.js";

const WARN = 45;
const LIMIT = 60;

// One small panel: the team total, my own count and my searches in the last hour.
export function createProgress() {
  const total = h("p", { class: "total" });
  const bar = h("progress", { max: 1, value: 0 });
  const mine = h("p", { class: "mine" });
  const rate = h("p", { class: "rate" });
  const warning = h("p", { class: "note-box", hidden: true });
  const el = h("section", { class: "panel progress-panel", "aria-labelledby": "progress-h" },
    h("h2", { id: "progress-h", class: "sr-only" }, "Progress"), total, bar, mine, rate, warning);
  let lastLevel = "";

  function update(counts, searches) {
    total.textContent = `${counts.done} of ${counts.total} firms done`;
    bar.max = Math.max(counts.total, 1);
    bar.value = counts.done;
    bar.setAttribute("aria-label", total.textContent);
    mine.textContent = `You: ${counts.mine.done} done`;
    rate.textContent = `Your searches in the last hour: ${searches} of ${LIMIT}`;
    const level = searches >= LIMIT ? "bad" : searches >= WARN ? "warn" : "";
    warning.hidden = !level;
    warning.className = `note-box ${level}`;
    warning.textContent = level === "bad"
      ? "The portal's hourly limit is reached. Please stop searching for a while."
      : level ? "Close to the portal's hourly limit. Slow down, or take a short break." : "";
    if (level && level !== lastLevel) announce(warning.textContent);
    lastLevel = level;
  }

  return { el, update };
}
