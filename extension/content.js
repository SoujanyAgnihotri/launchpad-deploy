// Adds the Deploy button to GitHub repo pages.
// GitHub changes pages without a full reload, so we re-check when the page changes.

const FALLBACK_DELAY_MS = 3000;

let current = null; // { repo, root, deployer, since }

function findCodeButton() {
  const scope = document.querySelector("main") ?? document;
  return [...scope.querySelectorAll("button, summary")].find(
    (el) => el.textContent.trim() === "Code" && el.offsetParent !== null
  );
}

function buildButton(repo) {
  const root = document.createElement("span");
  root.id = "launchpad-root";

  const button = document.createElement("button");
  button.type = "button";
  button.className = "launchpad-button";

  const note = document.createElement("span");
  note.className = "launchpad-note";
  note.setAttribute("aria-live", "polite");

  root.append(button, note);

  const deployer = createDeployer(repo, (state) => {
    const { status, message } = state;
    button.textContent = buttonLabel(state);
    button.title = message;
    // Something new to click uses the main colour; any work in progress looks the same
    if (state.update_available || state.fix_url) root.dataset.status = "idle";
    else root.dataset.status = BUSY.has(status) ? "building" : status;
    note.textContent = status === "failed" || status === "error" ? message : "";
  });
  button.addEventListener("click", () => deployer.click());

  return { repo, root, deployer, since: Date.now() };
}

function place() {
  const { root, since } = current;
  const codeButton = findCodeButton();
  if (codeButton) {
    // Sit beside the whole Code control, not inside its wrapper.
    const anchor = codeButton.closest("details") ?? codeButton;
    if (root.nextElementSibling !== anchor) {
      root.classList.remove("launchpad-floating");
      anchor.before(root);
    }
  } else if (!root.isConnected && Date.now() - since > FALLBACK_DELAY_MS) {
    // GitHub's layout may have changed: show the button in the corner instead.
    root.classList.add("launchpad-floating");
    document.body.append(root);
  }
}

function update() {
  const missing = document.title.startsWith("Page not found");
  const repo = missing ? null : repoFromUrl(location.href);
  if (current && current.repo !== repo) {
    current.deployer.stop();
    current.root.remove();
    current = null;
  }
  if (!repo) return;
  current ??= buildButton(repo);
  place();
}

let queued = false;
function queueUpdate() {
  if (queued) return;
  queued = true;
  setTimeout(() => {
    queued = false;
    update();
  }, 200);
}

// Coming back to the tab, perhaps after pushing code: look for a newer commit.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) current?.deployer.refresh();
});

new MutationObserver(queueUpdate).observe(document.documentElement, {
  childList: true,
  subtree: true,
});
setTimeout(queueUpdate, FALLBACK_DELAY_MS + 200);
update();
