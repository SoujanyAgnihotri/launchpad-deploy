"""Reads what LaunchPad needs from GitHub. Works on public repos, without a login."""

import os
import re
from pathlib import Path
from urllib.parse import quote

import httpx

from errors import DeployError

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
REGISTRY = "https://ghcr.io"
WORKFLOW = Path(__file__).with_name("workflow.yml")
MANIFEST_TYPES = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


def _get(url: str, **kwargs) -> httpx.Response:
    try:
        return httpx.get(url, timeout=15, follow_redirects=True, **kwargs)
    except httpx.HTTPError:
        raise DeployError("Couldn't reach GitHub", 502)


def _api(path: str, **params) -> httpx.Response:
    """GitHub allows 60 API requests an hour without a token; GITHUB_TOKEN raises that."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "launchpad"}
    if token := os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    reply = _get(f"{API}{path}", headers=headers, params=params)

    if reply.status_code == 401:
        raise DeployError("GitHub rejected GITHUB_TOKEN. Check or remove it", 502)
    out_of_requests = reply.headers.get("x-ratelimit-remaining") == "0"
    if reply.status_code == 429 or (reply.status_code == 403 and out_of_requests):
        raise DeployError("GitHub's hourly limit is used up. Try later", 503)
    if reply.status_code not in (200, 404):
        raise DeployError(f"GitHub returned an error ({reply.status_code})", 502)
    return reply


def _file(repo: str, commit: str, path: str) -> str | None:
    reply = _get(f"{RAW}/{repo}/{commit}/{path}")
    if reply.status_code == 404:
        return None
    if reply.status_code != 200:
        raise DeployError(f"GitHub returned an error ({reply.status_code})", 502)
    return reply.text


def latest(repo: str) -> tuple[str, str]:
    """The newest commit and its branch, read the way `git` does (no hourly limit)."""
    reply = _get(f"https://github.com/{repo}.git/info/refs", params={"service": "git-upload-pack"})
    found = re.search(r"([0-9a-f]{40}) HEAD\0.*?symref=HEAD:refs/heads/(\S+)", reply.text)
    if reply.status_code != 200 or not found:
        raise DeployError("This repo is private, empty or doesn't exist", 404)
    return found[1], found[2]


def exposed_port(repo: str, commit: str) -> int:
    """The port in the Dockerfile's last EXPOSE line, which Azure sends visitors to."""
    dockerfile = _file(repo, commit, "Dockerfile")
    if dockerfile is None:
        raise DeployError("Not supported: no Dockerfile in the main folder")
    ports = re.findall(r"^\s*EXPOSE\s+(\d+)(?:/tcp)?\b", dockerfile, re.I | re.M)
    if not ports or not 1 <= int(ports[-1]) <= 65535:
        raise DeployError("Not supported: the Dockerfile needs a line like EXPOSE 8080")
    return int(ports[-1])


def has_image_workflow(repo: str, commit: str) -> bool:
    """Whether any of the repo's workflows stores an image in GitHub's registry."""
    reply = _api(f"/repos/{repo}/contents/.github/workflows", ref=commit)
    if reply.status_code == 404:
        return False
    names = [item["name"] for item in reply.json() if item["name"].endswith((".yml", ".yaml"))]
    return any("ghcr.io" in (_file(repo, commit, f".github/workflows/{n}") or "") for n in names)


def new_workflow_url(repo: str, branch: str) -> str:
    """GitHub's "new file" page with the build workflow already filled in."""
    content = WORKFLOW.read_text(encoding="utf-8").replace("BRANCH", branch)
    return (
        f"https://github.com/{repo}/new/{quote(branch)}"
        f"?filename=.github/workflows/launchpad.yml&value={quote(content, safe='')}"
    )


def build_state(repo: str, commit: str) -> str:
    """'none', 'running', 'failed' or 'passed' for this commit's GitHub Actions runs."""
    reply = _api(f"/repos/{repo}/actions/runs", head_sha=commit)
    runs = reply.json().get("workflow_runs", []) if reply.status_code == 200 else []
    if not runs:
        return "none"
    if any(run["status"] != "completed" for run in runs):
        return "running"
    if all(run["conclusion"] in ("success", "skipped", "neutral") for run in runs):
        return "passed"
    return "failed"


def image_name(repo: str, commit: str) -> str:
    return f"ghcr.io/{repo.lower()}:{commit}"


def image_exists(repo: str, commit: str) -> bool:
    """Whether the public image is in GitHub's registry. Private counts as missing."""
    name = repo.lower()
    auth = _get(f"{REGISTRY}/token", params={"scope": f"repository:{name}:pull"})
    if auth.status_code != 200:
        return False
    headers = {"Authorization": f"Bearer {auth.json()['token']}", "Accept": MANIFEST_TYPES}
    return _get(f"{REGISTRY}/v2/{name}/manifests/{commit}", headers=headers).status_code == 200
