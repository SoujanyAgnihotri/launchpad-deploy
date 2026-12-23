"""Creates and checks Azure Container Apps, using your own `az login`."""

import hashlib
import os
import re
import time

import httpx
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import AzureCliCredential

import settings
from errors import DeployError

API = "https://management.azure.com"
RESOURCE_GROUP = os.getenv("LAUNCHPAD_RESOURCE_GROUP", "launchpad-rg")
ENVIRONMENT = os.getenv("LAUNCHPAD_ENVIRONMENT", "launchpad-env")

_credential = AzureCliCredential(process_timeout=60)  # az can be slow to start
_token = None
_subscription = None


def _headers() -> dict:
    global _token
    if _token is None or _token.expires_on < time.time() + 300:
        try:
            _token = _credential.get_token(f"{API}/.default")
        except ClientAuthenticationError:  # also covers "az isn't installed"
            raise DeployError("Not signed in to Azure. Run az login in a terminal", 503)
    return {"Authorization": f"Bearer {_token.token}"}


def _call(method: str, path: str, api_version: str = "2024-03-01", body=None) -> httpx.Response:
    try:
        reply = httpx.request(
            method,
            f"{API}{path}",
            params={"api-version": api_version},
            headers=_headers(),
            json=body,
            timeout=60,
        )
    except httpx.HTTPError:
        raise DeployError("Couldn't reach Azure", 502)
    if reply.status_code >= 400 and reply.status_code != 404:
        try:
            detail = reply.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            detail = f"error {reply.status_code}"
        raise DeployError(f"Azure said: {detail[:200]}", 502)
    return reply


def _group_path() -> str:
    global _subscription
    _subscription = _subscription or settings.subscription()
    if not _subscription:
        found = _call("GET", "/subscriptions", "2022-12-01").json().get("value", [])
        active = [sub["subscriptionId"] for sub in found if sub.get("state") == "Enabled"]
        if not active:
            raise DeployError("Your Azure login has no active subscription", 503)
        if len(active) > 1:
            raise DeployError("You have several Azure subscriptions. Set AZURE_SUBSCRIPTION_ID", 503)
        _subscription = active[0]
    return (
        f"/subscriptions/{_subscription}/resourceGroups/{RESOURCE_GROUP}"
        "/providers/Microsoft.App"
    )


def get_environment() -> dict:
    reply = _call("GET", f"{_group_path()}/managedEnvironments/{ENVIRONMENT}")
    if reply.status_code == 404:
        raise DeployError(f"Azure has no {ENVIRONMENT} in {RESOURCE_GROUP}. Run Setup.bat", 503)
    return reply.json()


def app_name(repo: str) -> str:
    """A valid Azure name: 2-32 lowercase letters, digits and single hyphens."""
    name = repo.split("/")[1].lower()
    slug = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
    if slug == name and 2 <= len(slug) <= 32 and slug[0].isalpha():
        return slug
    # The name had to change, so add a code to stop two repos sharing one app.
    code = hashlib.sha256(name.encode()).hexdigest()[:6]
    return f"app-{slug[:20].strip('-')}-{code}".replace("--", "-")


def _get_app(repo: str) -> dict | None:
    reply = _call("GET", f"{_group_path()}/containerApps/{app_name(repo)}")
    return None if reply.status_code == 404 else reply.json()


def _refuse_if_not_ours(repo: str) -> None:
    """Never change or delete an app that LaunchPad didn't create."""
    app = _get_app(repo)
    if app and (app.get("tags") or {}).get("created-by") != "launchpad":
        raise DeployError(f"Azure has another app called {app_name(repo)}, not made by LaunchPad", 409)


def running_app(repo: str) -> tuple[str, str] | None:
    """The commit and address of the app LaunchPad has live for this repo, if any."""
    app = _get_app(repo)
    if not app or (app.get("tags") or {}).get("created-by") != "launchpad":
        return None
    properties = app["properties"]
    if properties["provisioningState"] != "Succeeded":
        return None
    commit = properties["template"]["containers"][0]["image"].rpartition(":")[2]
    return commit, f"https://{properties['configuration']['ingress']['fqdn']}"


def delete_app(repo: str) -> None:
    _refuse_if_not_ours(repo)
    _call("DELETE", f"{_group_path()}/containerApps/{app_name(repo)}")


def app_is_gone(repo: str) -> bool:
    return _get_app(repo) is None


def start_app(environment: dict, repo: str, image: str, port: int) -> None:
    _refuse_if_not_ours(repo)
    properties = {
        "environmentId": environment["id"],
        "configuration": {
            "activeRevisionsMode": "Single",
            "ingress": {"external": True, "targetPort": port, "transport": "auto"},
        },
        "template": {
            "containers": [
                {"name": "app", "image": image, "resources": {"cpu": 0.25, "memory": "0.5Gi"}}
            ],
            # Sleeps when unused and never runs more than one copy, to limit cost
            "scale": {"minReplicas": 0, "maxReplicas": 1},
        },
    }
    if environment["properties"].get("workloadProfiles"):
        properties["workloadProfileName"] = "Consumption"
    _call(
        "PUT",
        f"{_group_path()}/containerApps/{app_name(repo)}",
        body={
            "location": environment["location"],
            "tags": {"created-by": "launchpad", "repo": repo},
            "properties": properties,
        },
    )


def check_app(repo: str, image: str) -> tuple[str | None, str]:
    """The app's address if it's up, else None and what it's still waiting for."""
    app = _get_app(repo)
    if app is None:
        return None, "Azure hasn't created the app yet"
    properties = app["properties"]
    if properties["provisioningState"] in ("Failed", "Canceled"):
        raise DeployError("Azure couldn't start the app. Check it in the Azure portal", 502)
    if (
        properties["provisioningState"] != "Succeeded"
        or properties["template"]["containers"][0]["image"] != image
    ):
        return None, "Azure is still setting it up"

    # Some environments never report a ready revision, so only compare when they do.
    ready = properties.get("latestReadyRevisionName")
    if ready and ready != properties.get("latestRevisionName"):
        return None, "the new version isn't ready"

    url = f"https://{properties['configuration']['ingress']['fqdn']}"
    try:
        # Also wakes the app, so it opens quickly when you click
        status = httpx.get(url, timeout=30).status_code
    except httpx.HTTPError as err:
        return None, f"its address can't be reached ({type(err).__name__})"
    if status >= 500:
        return None, f"it answers with error {status}. Check it listens on its EXPOSE port"
    return url, ""
