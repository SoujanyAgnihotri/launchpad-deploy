# Sets up LaunchPad on Windows. Safe to run again: it skips what is already done.
# Works with Windows PowerShell 5.1, so keep this file to plain ASCII characters.

$Root = Split-Path $PSScriptRoot -Parent
$Backend = Join-Path $Root "backend"
$SettingsFile = Join-Path $Backend "settings.json"
$Group = "launchpad-rg"
$Environment = "launchpad-env"

# Sign in through the browser, for this window only. It handles extra sign-in steps better.
$env:AZURE_CORE_ENABLE_BROKER_ON_WINDOWS = "false"

function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Good($text) { Write-Host "   $text" -ForegroundColor Green }
function Stop-Setup($text) {
    Write-Host "`n$text" -ForegroundColor Red
    Write-Host "Fix this, then run Setup.bat again. It carries on from where it stopped."
    exit 1
}
function Update-Path {
    if ($env:OS -ne "Windows_NT") { return }
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
        [Environment]::GetEnvironmentVariable("Path", "User")
}
function Install-App($id, $name) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Stop-Setup "$name is missing. Install it from its website."
    }
    $answer = Read-Host "   $name is missing. Install it now? (Y/n)"
    if ($answer -match "^[nN]") { Stop-Setup "LaunchPad needs $name." }
    winget install -e --id $id --accept-source-agreements --accept-package-agreements
    Update-Path
}
function Find-Python {
    foreach ($command in @(@("py", "-3"), @("python"))) {
        if (-not (Get-Command $command[0] -ErrorAction SilentlyContinue)) { continue }
        $options = @($command | Select-Object -Skip 1)
        & $command[0] @options -c "import sys; sys.exit(sys.version_info < (3, 10))" 2>$null
        if ($LASTEXITCODE -eq 0) { return , $command }
    }
}

Write-Host "LaunchPad setup" -ForegroundColor Yellow
Write-Host "This installs what LaunchPad needs and prepares your own Azure account."

Step "1 of 5: Python"
$python = Find-Python
if (-not $python) {
    Install-App "Python.Python.3.13" "Python 3.10 or newer"
    $python = Find-Python
}
if (-not $python) { Stop-Setup "Python still can't be found. Close this window and run Setup.bat again." }
$venvPython = Join-Path $Backend ".venv\Scripts\python.exe"
if ($env:OS -ne "Windows_NT") { $venvPython = Join-Path $Backend ".venv/bin/python" }
if (-not (Test-Path $venvPython)) {
    $options = @($python | Select-Object -Skip 1)
    & $python[0] @options -m venv (Join-Path $Backend ".venv")
}
& $venvPython -m pip install --quiet --disable-pip-version-check -r (Join-Path $Backend "requirements.txt")
if ($LASTEXITCODE -ne 0) { Stop-Setup "Couldn't install LaunchPad's Python packages." }
Good "Ready"

Step "2 of 5: Azure CLI"
if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    Install-App "Microsoft.AzureCLI" "The Azure CLI"
}
if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    Stop-Setup "The Azure CLI still can't be found. Close this window and run Setup.bat again."
}
Good "Ready"

Step "3 of 5: Sign in to Azure"
$subscription = az account show --query id --output tsv 2>$null
if (-not $subscription) {
    Write-Host "   Your browser will open. Choose the account that has your Azure subscription."
    az login --output none
    $subscription = az account show --query id --output tsv 2>$null
}
if (-not $subscription) {
    Write-Host "   No subscription was found with that sign-in."
    $tenant = Read-Host "   If a tenant ID is listed above, paste it here. Otherwise press Enter"
    if ($tenant) {
        az login --tenant $tenant.Trim() --output none
        $subscription = az account show --query id --output tsv 2>$null
    }
}
if (-not $subscription) { Stop-Setup "No Azure subscription found. Create one at https://azure.microsoft.com/free" }
$name = az account show --query name --output tsv
$answer = Read-Host "   LaunchPad will use the subscription '$name'. Is that right? (Y/n)"
if ($answer -match "^[nN]") {
    Stop-Setup "Choose another one with: az account set --subscription `"its name`""
}
Good "Using $name"

Step "4 of 5: Prepare Azure"
# 'az resource list' answers with nothing, not an error, when it isn't there yet
$existing = az resource list --name $Environment --resource-type Microsoft.App/managedEnvironments --query "[?resourceGroup=='$Group'].id" --output tsv
if ($LASTEXITCODE -ne 0) { Stop-Setup "Azure didn't answer. See the message above." }
if ($existing) {
    Good "Already prepared"
} else {
    # Some accounts, such as student ones, may only use certain regions
    $allowed = @(az policy assignment list --query "[].parameters.listOfAllowedLocations.value[]" --output tsv 2>$null | Where-Object { $_ })
    $region = "eastus"
    if ($allowed.Count -gt 0) {
        Write-Host "   Your account can use: $($allowed -join ', ')"
        $region = $allowed[0]
    }
    while ($true) {
        $answer = (Read-Host "   Azure region, ideally one near you (press Enter for $region)").Trim().ToLower()
        if (-not $answer) { $answer = $region }
        if ($allowed.Count -eq 0 -or $allowed -contains $answer) { $region = $answer; break }
        Write-Host "   Your account can't use $answer."
    }

    Write-Host "   This can take a few minutes."
    az extension add --name containerapp --upgrade --only-show-errors
    if ($LASTEXITCODE -ne 0) { Stop-Setup "Couldn't add the Container Apps extension." }
    az provider register --namespace Microsoft.App --wait
    if ($LASTEXITCODE -ne 0) { Stop-Setup "Couldn't turn on Container Apps for your subscription." }
    if ((az group exists --name $Group) -ne "true") {
        az group create --name $Group --location $region --output none
        if ($LASTEXITCODE -ne 0) { Stop-Setup "Couldn't create the resource group. Try another region." }
    }
    az containerapp env create --name $Environment --resource-group $Group --location $region --logs-destination none --output none
    if ($LASTEXITCODE -ne 0) { Stop-Setup "Couldn't create the Container Apps environment. Try another region." }
    Good "Created $Environment in $region"
}

Step "5 of 5: Your GitHub username"
$settings = $null
if (Test-Path $SettingsFile) { $settings = Get-Content $SettingsFile -Raw | ConvertFrom-Json }
$owner = ""
if ($settings) { $owner = $settings.owner }
while ($true) {
    $hint = ""
    if ($owner) { $hint = " (press Enter for $owner)" }
    $answer = (Read-Host "   LaunchPad only deploys repos from this account$hint").Trim()
    if (-not $answer) { $answer = $owner }
    if ($answer -match "^[A-Za-z0-9][A-Za-z0-9-]{0,38}$") { $owner = $answer; break }
    Write-Host "   Use just the username, such as octocat."
}
@{ owner = $owner; subscription = $subscription } | ConvertTo-Json | Set-Content $SettingsFile -Encoding UTF8
Good "Saved"

Write-Host "`nSetup is finished. One step is left, in your browser:" -ForegroundColor Yellow
Write-Host "   1. Open chrome://extensions, brave://extensions or edge://extensions"
Write-Host "   2. Turn on Developer mode"
Write-Host "   3. Click Load unpacked and choose this folder:"
Write-Host "      $(Join-Path $Root 'extension')"
Write-Host "`nFrom now on, double-click 'Start LaunchPad.bat' whenever you want to deploy."

$answer = Read-Host "`nStart LaunchPad now? (Y/n)"
if ($answer -notmatch "^[nN]" -and $env:OS -eq "Windows_NT") {
    Start-Process (Join-Path $Root "Start LaunchPad.bat")
}
