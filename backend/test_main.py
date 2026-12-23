"""Tests for the API. GitHub and Azure are faked, so nothing is deployed."""

import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import azure_client
import main
import settings

SHA = "a" * 40
REPO = "SoujanyAgnihotri/launchpad-hello"
FQDN = "launchpad-hello.example.azurecontainerapps.io"
client = TestClient(main.app, base_url="http://127.0.0.1", headers={"X-LaunchPad": "1"})


class FakeCloud:
    """Answers every request the server makes. Tests change its fields."""

    def __init__(self):
        self.commit = SHA
        self.dockerfile = "FROM python:3.13-slim\nEXPOSE 8080\n"
        self.workflow = "docker push ghcr.io/x"
        self.api_reply = None  # replaces every GitHub API answer
        self.runs = [{"status": "completed", "conclusion": "success"}]
        self.image_after = 0  # how many checks before the image appears
        self.environment_status = 200
        self.tags = {"created-by": "launchpad"}
        self.exists = True
        self.provisioning = "Succeeded"
        self.ready_revision = "rev1"
        self.site_status = 200
        self.running_image = f"ghcr.io/{REPO.lower()}:{SHA}"
        self.put_status = 201
        self.sent = None
        self.deletes = 0

    def __call__(self, method, url, **kwargs):
        if url.endswith("/info/refs"):
            if not self.commit:
                return httpx.Response(401)
            refs = f"0159{self.commit} HEAD\0thin-pack symref=HEAD:refs/heads/main agent=x"
            return httpx.Response(200, text=refs)
        if url.startswith("https://raw.githubusercontent.com/"):
            text = self.dockerfile if url.endswith("/Dockerfile") else self.workflow
            return httpx.Response(200 if text else 404, text=text or "")
        if url.startswith("https://api.github.com/") and self.api_reply:
            return self.api_reply
        if url.endswith("/contents/.github/workflows"):
            files = [{"name": "build.yml"}] if self.workflow else []
            return httpx.Response(200 if files else 404, json=files)
        if url.endswith("/actions/runs"):
            return httpx.Response(200, json={"workflow_runs": self.runs})
        if url == "https://ghcr.io/token":
            return httpx.Response(200, json={"token": "t"})
        if "/manifests/" in url:
            assert url == f"https://ghcr.io/v2/{REPO.lower()}/manifests/{SHA}"
            self.image_after -= 1
            return httpx.Response(404 if self.image_after >= 0 else 200)
        if url.endswith("/subscriptions"):
            return httpx.Response(200, json={"value": [{"subscriptionId": "s", "state": "Enabled"}]})
        if "/managedEnvironments/" in url:
            body = {
                "id": "env-id",
                "location": "Central India",
                "properties": {"workloadProfiles": [{"name": "Consumption"}]},
            }
            return httpx.Response(self.environment_status, json=body)
        if "/containerApps/" in url and method == "PUT":
            self.sent = (url, json.loads(json.dumps(kwargs["json"])))
            return httpx.Response(self.put_status, json={"error": {"message": "Quota reached"}})
        if "/containerApps/" in url and method == "DELETE":
            self.deletes += 1
            self.exists = False
            return httpx.Response(202)
        if "/containerApps/" in url:
            if not self.exists:
                return httpx.Response(404)
            properties = {
                "provisioningState": self.provisioning,
                "latestRevisionName": "rev1",
                "latestReadyRevisionName": self.ready_revision,
                "template": {"containers": [{"image": self.running_image}]},
                "configuration": {"ingress": {"fqdn": FQDN}},
            }
            return httpx.Response(200, json={"tags": self.tags, "properties": properties})
        if url == f"https://{FQDN}":
            return httpx.Response(self.site_status)
        raise AssertionError(f"Unexpected request: {method} {url}")


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    fake = FakeCloud()
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(httpx, "get", lambda url, **kw: fake("GET", url, **kw))
    monkeypatch.setattr(httpx, "request", fake)
    monkeypatch.setattr(main.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(main.time, "sleep", lambda s: setattr(clock, "now", clock.now + s))
    monkeypatch.setattr(azure_client, "_subscription", None)
    token = SimpleNamespace(token="t", expires_on=time.time() + 3600)
    monkeypatch.setattr(azure_client, "_token", token)
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    monkeypatch.delenv("LAUNCHPAD_OWNER", raising=False)
    monkeypatch.delenv("AZURE_SUBSCRIPTION_ID", raising=False)
    settings.save(owner="SoujanyAgnihotri")
    main.deployments.clear()
    return fake


def deploy(repo=REPO):
    return client.post("/deployments", json={"repo": repo})


def result(repo=REPO):
    reply = deploy(repo)
    assert reply.status_code == 202, reply.text
    return client.get(f"/deployments/{reply.json()['id']}").json()


def test_deploys_the_latest_commit(cloud):
    done = result()
    assert (done["status"], done["app_url"]) == ("live", f"https://{FQDN}")
    url, body = cloud.sent
    assert url.endswith("/resourceGroups/launchpad-rg/providers/Microsoft.App/containerApps/launchpad-hello")
    properties = body["properties"]
    assert properties["template"]["containers"][0]["image"] == f"ghcr.io/{REPO.lower()}:{SHA}"
    assert properties["template"]["scale"] == {"minReplicas": 0, "maxReplicas": 1}
    assert properties["configuration"]["ingress"]["targetPort"] == 8080
    assert properties["workloadProfileName"] == "Consumption"


def test_environment_that_never_reports_a_ready_revision(cloud):
    cloud.ready_revision = None
    assert result()["status"] == "live"


def test_waits_for_a_running_build(cloud):
    cloud.runs = [{"status": "in_progress", "conclusion": None}]
    cloud.image_after = 20
    assert result()["status"] == "live"


@pytest.mark.parametrize(
    "runs, message",
    [
        ([], "hasn't started"),
        ([{"status": "completed", "conclusion": "failure"}], "build failed"),
        ([{"status": "completed", "conclusion": "success"}], "isn't public"),
        ([{"status": "queued", "conclusion": None}], "took too long"),
    ],
)
def test_missing_image(cloud, runs, message):
    cloud.runs, cloud.image_after = runs, 10_000
    done = result()
    assert done["status"] == "failed" and message in done["message"]
    assert cloud.sent is None


@pytest.mark.parametrize(
    "change, message",
    [
        ({"provisioning": "Failed"}, "couldn't start"),
        ({"ready_revision": "old"}, "new version isn't ready"),
        ({"running_image": "older"}, "still setting it up"),
        ({"site_status": 503}, "error 503"),
        ({"put_status": 400}, "Quota reached"),
    ],
)
def test_azure_problems(cloud, change, message):
    vars(cloud).update(change)
    done = result()
    assert done["status"] == "failed" and message in done["message"]


@pytest.mark.parametrize(
    "change, status, message",
    [
        ({"dockerfile": None}, 422, "no Dockerfile"),
        ({"dockerfile": "FROM x"}, 422, "EXPOSE"),
        ({"commit": None}, 404, "private, empty"),
        ({"environment_status": 404}, 503, "launchpad-env"),
    ],
)
def test_refused_before_starting(cloud, change, status, message):
    vars(cloud).update(change)
    reply = deploy()
    assert reply.status_code == status and message in reply.json()["detail"]


def test_not_signed_in(cloud, monkeypatch):
    def fail(*args):
        raise azure_client.ClientAuthenticationError("no login")

    monkeypatch.setattr(azure_client, "_token", None)
    monkeypatch.setattr(azure_client, "_credential", SimpleNamespace(get_token=fail))
    assert "az login" in deploy().json()["detail"]


def test_only_the_owner_and_the_extension_can_deploy(cloud):
    assert deploy("someone/else").status_code == 403
    outsider = TestClient(main.app, base_url="http://127.0.0.1")
    assert outsider.post("/deployments", json={"repo": REPO}).status_code == 403
    wrong_host = TestClient(main.app, base_url="http://evil.example", headers={"X-LaunchPad": "1"})
    assert wrong_host.get("/health").status_code == 400


@pytest.mark.parametrize("name", ["ok-app", "My_App", "my.app", "9lives", "_", "a" * 80, "a--b"])
def test_app_names_are_valid(name):
    result_name = azure_client.app_name(f"me/{name}")
    assert len(result_name) <= 32 and "--" not in result_name
    assert result_name[0].isalpha() and result_name[-1].isalnum()


def test_similar_repo_names_get_different_apps():
    assert len({azure_client.app_name(f"me/{n}") for n in ["my-app", "my_app", "my.app"]}) == 3


STATUS = f"/repos/{REPO}"


def test_offers_a_workflow_when_the_repo_has_none(cloud):
    cloud.workflow, cloud.image_after = None, 10_000
    done = result()
    assert done["status"] == "failed" and "needs a build workflow" in done["message"]
    assert done["fix_url"].startswith(
        f"https://github.com/{REPO}/new/main?filename=.github/workflows/launchpad.yml&value="
    )
    assert "BRANCH" not in done["fix_url"] and "main" in done["fix_url"]


def test_a_workflow_that_stores_no_image_does_not_count(cloud):
    cloud.workflow, cloud.image_after = "run: pytest", 10_000
    assert result()["fix_url"]


def test_github_limit(cloud):
    cloud.image_after = 10_000
    cloud.api_reply = httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
    assert "limit" in result()["message"]


def test_status_shows_the_live_app_and_updates(cloud):
    now = client.get(STATUS).json()
    assert (now["status"], now["commit"], now["update_available"]) == ("live", SHA, False)
    cloud.commit = "b" * 40
    now = client.get(STATUS).json()
    assert (now["commit"], now["update_available"]) == (SHA, True)


def test_status_is_idle_without_an_app(cloud):
    cloud.exists = False
    assert client.get(STATUS).json()["status"] == "idle"
    assert client.get("/repos/someone/else").json()["status"] == "idle"


def test_delete(cloud):
    job = client.delete(STATUS).json()
    assert job["status"] == "deleting"
    assert client.get(f"/deployments/{job['id']}").json()["status"] == "deleted"
    assert cloud.deletes == 1 and client.get(STATUS).json()["status"] == "idle"


def test_never_touches_an_app_it_did_not_make(cloud):
    cloud.tags = None
    job = client.delete(STATUS).json()
    assert "not made by LaunchPad" in client.get(f"/deployments/{job['id']}").json()["message"]
    assert "not made by LaunchPad" in result()["message"]
    assert cloud.deletes == 0 and cloud.sent is None
    assert client.get(STATUS).json()["status"] == "idle"


def test_cannot_delete_other_peoples_apps(cloud):
    assert client.delete("/repos/someone/else").status_code == 403
    assert cloud.deletes == 0


def test_username_setup(cloud):
    settings.FILE.unlink()
    assert client.get("/settings").json() == {"owner": None}
    assert "GitHub username" in deploy().json()["detail"]
    assert client.put("/settings", json={"owner": "bad name!"}).status_code == 422
    assert client.put("/settings", json={"owner": "soujanyagnihotri"}).status_code == 200
    assert deploy().status_code == 202


def test_reads_settings_written_by_windows_powershell(cloud):
    settings.FILE.write_bytes(b'\xef\xbb\xbf{"owner": "me", "subscription": "abc"}')
    assert (settings.owner(), settings.subscription()) == ("me", "abc")
