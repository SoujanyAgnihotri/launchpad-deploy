// The only part of the extension that talks to the API.
// When you move to Azure, change API here and host_permissions in manifest.json.
const API = "http://127.0.0.1:8000";

async function callApi(path, options = {}) {
  let response;
  try {
    response = await fetch(API + path, {
      ...options,
      // The server refuses requests without this, which keeps other websites out
      headers: { ...options.headers, "X-LaunchPad": "1" },
    });
  } catch {
    return { ok: false, error: "Can't reach the LaunchPad server. Is it running?" };
  }
  const body = await response.json().catch(() => null);
  if (response.ok) return { ok: true, data: body };
  const detail = body?.detail;
  return {
    ok: false,
    error: typeof detail === "string" ? detail : `Server error (${response.status})`,
  };
}

function sendJson(method, path, body) {
  return callApi(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function mayOpen(url, repo) {
  const { protocol, hostname, pathname } = new URL(url);
  if (protocol !== "https:") return false;
  if (hostname === "github.com") return pathname.startsWith(`/${repo}/new/`);
  return hostname.endsWith(".azurecontainerapps.io");
}

// repo is always "owner/name", already checked by repoFromUrl
const handlers = {
  settings: () => callApi("/settings"),
  saveOwner: ({ owner }) => sendJson("PUT", "/settings", { owner }),
  current: ({ repo }) => callApi(`/repos/${repo}`),
  deploy: ({ repo }) => sendJson("POST", "/deployments", { repo }),
  delete: ({ repo }) => callApi(`/repos/${repo}`, { method: "DELETE" }),
  job: ({ id }) => callApi(`/deployments/${encodeURIComponent(id)}`),

  async open({ url, repo }) {
    if (!mayOpen(url, repo)) return { ok: false, error: "Unexpected link" };
    await chrome.tabs.create({ url });
    return { ok: true };
  },
};

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  const handler = handlers[message?.type];
  if (!handler) return false;
  Promise.resolve(handler(message))
    .then(sendResponse)
    .catch((err) => sendResponse({ ok: false, error: String(err) }));
  return true; // reply comes later
});
