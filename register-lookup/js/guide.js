// The guide reads well without this file. It adds the team's upload folder button and the print button.
import { createStore } from "./store.js";
import { loadSession } from "./session.js";

const steps = document.getElementById("steps");
const wide = matchMedia("(min-width: 960px)");
const fit = () => { steps.open = wide.matches; };
wide.addEventListener("change", fit);
fit();
steps.addEventListener("click", (event) => {
  if (event.target.closest("a") && !wide.matches) steps.open = false;
});

const print = document.getElementById("print");
print.hidden = false;
print.addEventListener("click", () => window.print());

async function showUploadFolder() {
  const session = loadSession();
  // the demo has no folder; team data needs the repository and the token of this tab
  if (session.mode !== "local" && !(session.mode === "github" && session.repo && session.token)) return;
  const store = createStore(session.mode === "github"
    ? { mode: "github", repo: session.repo, token: session.token } : { mode: "local" });
  try {
    await store.connect();
    const url = store.snapshot().state.uploadUrl;
    if (!url) return;
    const link = document.getElementById("upload-link");
    link.href = url;
    link.hidden = false;
    document.getElementById("upload-none").hidden = true;
  } catch {
    // stays on the text that says where the button will appear
  } finally {
    store.close();
  }
}
showUploadFolder();
