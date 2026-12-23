import { h, icon, openDialog, copyButton } from "./dom.js";

export function helpDialog() {
  let d;
  const row = (key, text) => h("p", {}, h("kbd", {}, key), ` ${text}`);
  d = openDialog("Keyboard shortcuts",
    row("1", "Downloaded shareholder file"), row("2", "Downloaded balance sheet"), row("3", "Not found"), row("4", "No files"),
    row("N", "Next firm"), row("C", "Copy the register number"), row("?", "Show this help"),
    h("p", { class: "hint" }, "Shortcuts do nothing while you type in a box. Press the same label key again to take the tick away."),
    h("div", { class: "dialog-actions" }, h("button", { type: "button", onclick: () => d.close() }, "Close")));
}

// Copies at once; the link holds the access key, so it is never put on screen unless copying fails.
export async function inviteDialog(link) {
  let copied = true;
  try { await navigator.clipboard.writeText(link); } catch { copied = false; }
  let d;
  const manual = h("input", { type: "text", readOnly: true, value: link, "aria-label": "Invite link", onfocus: () => manual.select() });
  d = openDialog("Invite a teammate",
    h("p", { role: "status" }, copied ? "The invite link is copied." : "Copy this link:"),
    copied ? null : manual,
    h("p", { class: "note-box warn" }, "Anyone with this link can see and change the list. Send it only to teammates."),
    h("div", { class: "dialog-actions" }, copyButton("invite link", () => link),
      h("button", { type: "button", class: "btn-dark", onclick: () => d.close() }, "Done")));
}

export function menuDialog({ name, mode, pending, onHandBack, onSignOut }) {
  let d;
  const where = { demo: "You are trying the demo. Nothing is saved.", local: "You are working on this computer only.", github: "You are connected to the team data." };
  const error = h("p", { class: "note-box bad", role: "alert", hidden: true });
  const handBack = h("button", { type: "button" }, "Hand back my open firms");
  let sure = false;
  handBack.addEventListener("click", async () => {
    if (!sure) {
      sure = true;
      handBack.textContent = "Yes, hand them back";
      return;
    }
    handBack.disabled = true;
    try {
      await onHandBack();
      d.close();
    } catch {
      handBack.disabled = false;
      error.textContent = "That did not work. Check your connection and try again.";
      error.hidden = false;
    }
  });
  d = openDialog(name,
    h("p", {}, where[mode]),
    h("p", {}, "Stopping early? Hand back your open firms so that others can take them. Firms with a note stay yours."),
    handBack, error,
    pending ? h("p", { class: "note-box warn" }, "Some changes are not sent yet. Wait until it says Saved before you sign out.") : null,
    h("div", { class: "dialog-actions" },
      h("button", { type: "button", onclick: () => { d.close(); onSignOut(); } }, "Sign out"),
      h("button", { type: "button", class: "btn-dark", onclick: () => d.close() }, "Close")));
}

export function navButton(iconName, text, onclick) {
  return h("button", { type: "button", onclick, title: text }, icon(iconName), h("span", {}, text));
}
