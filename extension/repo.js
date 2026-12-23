// Shared by the GitHub page script and the popup.

// First path segments on github.com that are site pages, not repo owners.
const NOT_OWNERS = new Set([
  "about", "account", "apps", "codespaces", "collections", "contact",
  "customer-stories", "dashboard", "enterprise", "events", "explore",
  "features", "issues", "login", "logout", "marketplace", "new",
  "notifications", "orgs", "organizations", "pricing", "pulls", "search",
  "security", "sessions", "settings", "signup", "site", "solutions",
  "sponsors", "stars", "team", "topics", "trending", "users",
]);

// Returns "owner/name" on a repo's main page or a branch/folder page, else null.
function repoFromUrl(url) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  if (parsed.hostname !== "github.com") return null;
  const [owner, name, section] = parsed.pathname.split("/").filter(Boolean);
  if (!owner || !name || NOT_OWNERS.has(owner.toLowerCase())) return null;
  if (section && section !== "tree") return null;
  return `${owner}/${name}`;
}

const BUTTON_LABELS = {
  idle: "Deploy",
  checking: "Checking…",
  queued: "Queued…",
  building: "Building…",
  starting: "Starting…",
  deleting: "Deleting…",
  live: "Open app",
  failed: "Try again",
  error: "Try again",
};
const BUSY = new Set(["checking", "queued", "building", "starting", "deleting"]);
const REFRESH_GAP_MS = 10_000;

function buttonLabel(state) {
  if (state.fix_url) return "Add workflow";
  if (state.update_available) return "Deploy update";
  return BUTTON_LABELS[state.status] ?? "Deploy";
}

// Runs one repo's deploy flow and reports each state through onChange.
// Call stop() when the page or popup moves on, so old replies are ignored.
function createDeployer(repo, onChange) {
  let state = { status: "idle", message: "Deploy this repo with LaunchPad" };
  let stopped = false;
  let timer;
  let checkedAt = 0;

  function set(next) {
    if (stopped) return;
    state = next.status === "deleted" ? { status: "idle", message: next.message } : next;
    onChange(state);
    if (BUSY.has(state.status) && state.id) timer = setTimeout(poll, 1500);
  }

  function apply(reply) {
    set(reply.ok ? reply.data : { status: "error", message: reply.error });
  }

  async function ask(message) {
    try {
      return await chrome.runtime.sendMessage({ repo, ...message });
    } catch {
      return { ok: false, error: "Extension was updated. Refresh this page." };
    }
  }

  async function start(type, message) {
    if (BUSY.has(state.status)) return;
    set({ status: "checking", message });
    apply(await ask({ type }));
  }

  async function poll() {
    apply(await ask({ type: "job", id: state.id }));
  }

  // Asks what is live now: a running job, the live app, or a newer commit.
  async function refresh() {
    const settled = ["idle", "live"].includes(state.status) || state.fix_url;
    if (!settled || Date.now() - checkedAt < REFRESH_GAP_MS) return;
    checkedAt = Date.now();
    const before = state;
    const reply = await ask({ type: "current" });
    if (reply?.ok && state === before) set(reply.data);
  }

  onChange(state);
  refresh();

  return {
    refresh,
    async click() {
      if (state.fix_url) await ask({ type: "open", url: state.fix_url });
      else if (state.status === "live" && !state.update_available) await this.open();
      else await start("deploy", "Checking the repo");
    },
    open: () => ask({ type: "open", url: state.app_url }),
    remove: () => start("delete", "Deleting the app"),
    stop() {
      stopped = true;
      clearTimeout(timer);
    },
  };
}
