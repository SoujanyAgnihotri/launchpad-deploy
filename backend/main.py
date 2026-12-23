"""LaunchPad API: takes a GitHub repo and runs it on Azure Container Apps.

GitHub Actions builds the image when you push. This server waits for that image,
starts it on Azure and reports progress to the browser extension.

Run it on your own computer only: it acts with your Azure login.
"""

import secrets
import time
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Path, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import azure_client as azure
import github_client as github
import settings
from errors import DeployError

MAX_DEPLOYMENTS = 200
POLL_SECONDS = 5
BUILD_CHECK_SECONDS = 60  # spaced out because of GitHub's hourly limit
BUILD_TIMEOUT = 15 * 60
START_TIMEOUT = 5 * 60
DELETE_TIMEOUT = 5 * 60

# What GitHub allows in names
OWNER = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}"
NAME = r"[A-Za-z0-9._-]{1,100}"
OwnerPath = Annotated[str, Path(pattern=rf"^{OWNER}$")]
NamePath = Annotated[str, Path(pattern=rf"^{NAME}$")]

BUSY = {"queued", "building", "starting", "deleting"}
deployments: dict[str, dict] = {}


def require_extension(x_launchpad: str | None = Header(default=None)):
    """Browsers won't let other websites send this header, so they can't deploy."""
    if x_launchpad != "1":
        raise HTTPException(403, "Only the LaunchPad extension can use this")


app = FastAPI(title="LaunchPad API", dependencies=[Depends(require_extension)])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.exception_handler(DeployError)
def show_deploy_error(_request: Request, err: DeployError):
    return JSONResponse({"detail": str(err)}, status_code=err.status)


class RepoRequest(BaseModel):
    repo: str = Field(pattern=rf"^{OWNER}/{NAME}$")


class SettingsRequest(BaseModel):
    owner: str = Field(pattern=rf"^{OWNER}$")


def new_job(repo: str, commit: str, status: str, message: str) -> dict:
    if len(deployments) >= MAX_DEPLOYMENTS:
        deployments.pop(next(iter(deployments)))  # drop the oldest
    job = {
        "id": secrets.token_hex(6),
        "repo": repo,
        "commit": commit,
        "status": status,
        "message": message,
        "app_url": None,
        "update_available": False,
        "fix_url": None,
    }
    deployments[job["id"]] = job
    return job


def busy_job(repo: str) -> dict | None:
    for job in deployments.values():
        if job["repo"].lower() == repo.lower() and job["status"] in BUSY:
            return job
    return None


def is_mine(repo: str) -> bool:
    owner = settings.owner()
    return bool(owner) and repo.split("/")[0].lower() == owner.lower()


def require_mine(repo: str) -> None:
    owner = settings.owner()
    if not owner:
        raise DeployError("First add your GitHub username: click the LaunchPad icon in your toolbar", 409)
    if not is_mine(repo):
        raise DeployError(f"LaunchPad only deploys {owner}'s repos", 403)


def wait_for_image(job: dict, branch: str) -> None:
    repo, commit = job["repo"], job["commit"]
    if github.image_exists(repo, commit):
        return
    if not github.has_image_workflow(repo, commit):
        raise DeployError(
            "This repo needs a build workflow. Click the button, then commit the file on GitHub",
            fix_url=github.new_workflow_url(repo, branch),
        )

    started = time.monotonic()
    next_build_check = 0.0
    last_state = None
    while not github.image_exists(repo, commit):
        elapsed = time.monotonic() - started
        if elapsed > BUILD_TIMEOUT:
            raise DeployError("The build took too long. Check the repo's Actions tab")
        if elapsed >= next_build_check:
            state = github.build_state(repo, commit)
            if state == "failed":
                raise DeployError("The build failed. Check the repo's Actions tab")
            # Look twice before giving up: a new build or image can take a moment to show
            if state == last_state == "none":
                raise DeployError("GitHub hasn't started a build. Check the repo's Actions tab")
            if state == last_state == "passed":
                raise DeployError("The build passed but its image isn't public on GitHub")
            wait = BUILD_CHECK_SECONDS if state == "running" else 3 * POLL_SECONDS
            next_build_check = elapsed + wait
            last_state = state
        time.sleep(POLL_SECONDS)


def wait_for_app(job: dict, image: str) -> str:
    started = time.monotonic()
    waiting_for = ""
    while time.monotonic() - started < START_TIMEOUT:
        url, waiting_for = azure.check_app(job["repo"], image)
        if url:
            return url
        time.sleep(POLL_SECONDS)
    raise DeployError(f"Not ready after 5 minutes: {waiting_for}")


def run_deployment(job: dict, environment: dict, port: int, branch: str) -> None:
    job.update(status="building", message="Waiting for GitHub to build the image")
    wait_for_image(job, branch)
    job.update(status="starting", message="Starting the app on Azure")
    image = github.image_name(job["repo"], job["commit"])
    azure.start_app(environment, job["repo"], image, port)
    url = wait_for_app(job, image)
    job.update(status="live", message="Your app is live", app_url=url)


def run_delete(job: dict) -> None:
    azure.delete_app(job["repo"])
    started = time.monotonic()
    while not azure.app_is_gone(job["repo"]):
        if time.monotonic() - started > DELETE_TIMEOUT:
            raise DeployError("Azure is taking a long time. Check the app in the Azure portal")
        time.sleep(POLL_SECONDS)
    job.update(status="deleted", message="App deleted from Azure")


def run_job(work, job: dict, *args) -> None:
    try:
        work(job, *args)
    except DeployError as err:
        job.update(status="failed", message=str(err), fix_url=err.fix_url)
    except Exception:
        job.update(status="failed", message="Something went wrong. See the server window")
        raise


@app.get("/settings")
def get_settings():
    return {"owner": settings.owner()}


@app.put("/settings")
def put_settings(body: SettingsRequest):
    settings.save(owner=body.owner)
    return get_settings()


@app.get("/repos/{owner}/{name}")
def get_repo(owner: OwnerPath, name: NamePath):
    """What the button should show when a repo page opens."""
    repo = f"{owner}/{name}"
    if job := busy_job(repo):
        return job
    idle = {"status": "idle", "message": "Deploy this repo with LaunchPad"}
    if not is_mine(repo):
        return idle
    running = azure.running_app(repo)
    if not running:
        return idle
    commit, url = running
    try:
        update = github.latest(repo)[0] != commit
    except DeployError:
        update = False
    return {
        "repo": repo,
        "commit": commit,
        "status": "live",
        "message": "A newer commit is ready to deploy" if update else "Your app is live",
        "app_url": url,
        "update_available": update,
    }


@app.delete("/repos/{owner}/{name}", status_code=202)
def delete_repo_app(owner: OwnerPath, name: NamePath, background: BackgroundTasks):
    repo = f"{owner}/{name}"
    require_mine(repo)
    if job := busy_job(repo):
        return job
    job = new_job(repo, "", "deleting", "Deleting the app from Azure")
    background.add_task(run_job, run_delete, job)
    return dict(job)


@app.post("/deployments", status_code=202)
def create_deployment(body: RepoRequest, background: BackgroundTasks):
    require_mine(body.repo)
    if job := busy_job(body.repo):
        return job
    commit, branch = github.latest(body.repo)
    port = github.exposed_port(body.repo, commit)
    environment = azure.get_environment()
    job = new_job(body.repo, commit, "queued", "Waiting to start")
    background.add_task(run_job, run_deployment, job, environment, port, branch)
    return dict(job)


@app.get("/deployments/{job_id}")
def get_deployment(job_id: str):
    job = deployments.get(job_id)
    if job is None:
        raise HTTPException(404, "The server restarted. Refresh this page")
    return job
