# LaunchPad

A browser extension (Chrome, Edge, Brave) that adds a **Deploy** button to your GitHub
repos. One click runs the repo on Azure Container Apps and gives you a public link.

![The Deploy button on a GitHub repo page](docs/github-deploy.png)

## How it works

```mermaid
flowchart LR
  push[You push code] --> actions[GitHub Actions builds the image]
  actions --> registry[(GitHub registry)]
  button[Deploy button] --> server[LaunchPad server on your computer]
  server -->|waits for the image| registry
  server -->|your az login| azure[Azure Container Apps]
  azure --> link[Public link]
```

The button shows each stage, then turns into **Open app**. It also becomes:

- **Deploy update** when your repo has a newer commit than the live app
- **Add workflow** when the repo has no image build yet. It opens GitHub with the file
  filled in, ready for you to commit

Click the LaunchPad icon in your toolbar to delete an app from Azure or change your
GitHub username.

## Set up on Windows

1. [Download launchpad.zip](https://github.com/SoujanyAgnihotri/launchpad-deploy/releases/latest/download/launchpad.zip) and unzip it somewhere you'll keep it.
2. Double-click `Setup.bat` and answer its questions. It installs Python and the Azure CLI
   if they're missing, signs you in and prepares your Azure account. You can run it again safely.
3. Open `chrome://extensions` (or `brave://extensions`, `edge://extensions`), turn on
   **Developer mode**, click **Load unpacked** and choose the `extension` folder.
4. Double-click `Start LaunchPad.bat` whenever you want to deploy, and keep its window open.

<details>
<summary>Set up on Mac or Linux</summary>

Install Python 3.10 or newer and the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), then:

```
az login
az extension add --name containerapp --upgrade
az provider register --namespace Microsoft.App --wait
az group create --name launchpad-rg --location eastus
az containerapp env create --name launchpad-env --resource-group launchpad-rg --location eastus --logs-destination none

cd backend
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn main:app --port 8000
```

Load the extension as in step 3 above. It asks for your GitHub username the first time.

</details>

## What a repo needs

- to be public and on your own GitHub account
- a `Dockerfile` in the main folder with a line such as `EXPOSE 8080`
- the build workflow, which the **Add workflow** button gives you

Projects made of several containers aren't supported yet.

## Cost and safety

- Apps run on **your** Azure account. Each is limited to 0.25 vCPU, 0.5 GiB and one copy,
  and sleeps when unused.
- The server only deploys your own repos, refuses requests from other websites, and never
  changes an Azure app it didn't create.
- It acts with your Azure login, so run it on your own computer and don't put it online.
- `az group delete --name launchpad-rg` removes everything LaunchPad made.

## Settings

`Setup.bat` and the toolbar popup save your choices in `backend/settings.json`. These
optional environment variables override them:

| Name | Use |
|---|---|
| `LAUNCHPAD_OWNER` | The GitHub account to deploy from |
| `AZURE_SUBSCRIPTION_ID` | Which Azure subscription to use |
| `LAUNCHPAD_RESOURCE_GROUP`, `LAUNCHPAD_ENVIRONMENT` | Azure names, if not the defaults |
| `GITHUB_TOKEN` | Raises GitHub's limit of 60 API requests an hour |

## Develop

```
cd backend
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest
```

GitHub and Azure are faked in the tests, so nothing is deployed. To publish a new version,
push a tag such as `v1.0.1`; GitHub Actions tests it and attaches `launchpad.zip` to a release.
The landing page is in `docs`.
