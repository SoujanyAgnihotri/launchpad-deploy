const $ = (id) => document.getElementById(id);
const send = (message) => chrome.runtime.sendMessage(message);

let deployer = null;

function askForUsername(current = "") {
  $("main").hidden = true;
  $("setup").hidden = false;
  $("username").value = current;
  $("username").focus();
}

$("setup").addEventListener("submit", async (event) => {
  event.preventDefault();
  const owner = $("username").value.trim();
  const reply = await send({ type: "saveOwner", owner });
  $("server").textContent = reply.ok ? "Username saved" : reply.error;
  if (reply.ok) showRepo(owner);
});

function showConfirm(show) {
  $("confirm").hidden = !show;
  for (const id of ["deploy", "open", "delete"]) $(id).style.display = show ? "none" : "";
  if (show) $("no").focus();
}

function showState(state) {
  const live = state.status === "live";
  showConfirm(false);
  $("deploy").textContent = buttonLabel(state);
  $("open").hidden = !(live && state.update_available);
  $("delete").hidden = !live;
  $("message").textContent = state.status === "idle" ? "" : state.message;
  if (live) $("message").textContent += ` (live version: ${state.commit.slice(0, 7)})`;
}

async function showRepo(owner) {
  $("setup").hidden = true;
  $("main").hidden = false;
  $("owner").firstElementChild.textContent = `Deploys repos from ${owner}`;
  $("change").onclick = () => askForUsername(owner);

  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const repo = tab?.url ? repoFromUrl(tab.url) : null;
  $("actions").hidden = !repo;
  $("repo").textContent = repo ?? "Open a GitHub repo to deploy it.";
  deployer?.stop();
  if (!repo) return;

  $("question").textContent = `Delete ${repo.split("/")[1]} from Azure? Its link will stop working. Your GitHub repo isn't touched.`;
  deployer = createDeployer(repo, showState);
}

$("deploy").addEventListener("click", () => deployer.click());
$("open").addEventListener("click", () => deployer.open());
$("delete").addEventListener("click", () => showConfirm(true));
$("no").addEventListener("click", () => showConfirm(false));
$("yes").addEventListener("click", () => deployer.remove());

send({ type: "settings" }).then((reply) => {
  $("server").textContent = reply.ok ? "Server is running" : reply.error;
  if (!reply.ok) return;
  if (reply.data.owner) showRepo(reply.data.owner);
  else askForUsername();
});
