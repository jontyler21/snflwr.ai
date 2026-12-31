# Starts snflwr.ai on this computer (Windows).
#
#   .\start_snflwr.ps1                             start snflwr.ai
#   .\start_snflwr.ps1 --setup-email               turn on safety alert emails to parents
#   .\start_snflwr.ps1 --setup-safety-contact      name an adult who is told about harm at home
#   .\start_snflwr.ps1 --confirm-safety-contact    type the code that this adult got by email
#
# If Windows answers "running scripts is disabled on this system", use START_SNFLWR.bat
# with the same words. It runs this file.

param(
    # For the window with the start button, which stops this script itself.
    [switch]$Headless,
    [Parameter(Position = 0)]
    [ValidateSet("", "--setup-email", "--setup-safety-contact", "--confirm-safety-contact",
        "setup-email", "setup-safety-contact", "confirm-safety-contact")]
    [string]$Setup = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Setup = $Setup -replace "^--", ""

# .env, the tutor's instructions and what Python prints are all UTF-8
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }  # no console
$env:PYTHONUTF8 = "1"
# Without a byte order mark, which Ollama and Linux read as part of the first word.
$utf8 = New-Object System.Text.UTF8Encoding $false
# What the texts of the setup steps and the dashboard tell people to type.
if (-not $env:SNFLWR_SETUP_COMMAND) { $env:SNFLWR_SETUP_COMMAND = ".\start_snflwr.ps1" }

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location -LiteralPath $ScriptDir

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Run a program without its error output. Windows PowerShell takes the first line that a
# program writes there for a failure and ends the script, as soon as that output is
# redirected. Only $LASTEXITCODE says whether it worked.
function Invoke-Quietly {
    param([scriptblock]$Command)
    $ErrorActionPreference = "Continue"
    & $Command 2>$null
}

function Stop-WithError {
    param([string[]]$Lines)
    Write-Host ""
    Write-Host "ERROR: $($Lines[0])" -ForegroundColor Red
    $Lines | Select-Object -Skip 1 | ForEach-Object { Write-Host $_ -ForegroundColor Yellow }
    exit 1
}

function Test-Address {
    param([string]$Url)
    try {
        $null = Invoke-WebRequest -Uri $Url -TimeoutSec 5 -UseBasicParsing
        return $true
    } catch {
        return $false
    }
}

function Test-Program {
    param([string]$Name)
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

# A program that was installed a moment ago is in the PATH of new windows only.
function Add-NewPrograms {
    $known = $env:Path -split ";"
    $new = foreach ($place in "Machine", "User") {
        [Environment]::GetEnvironmentVariable("Path", $place) -split ";" |
            Where-Object { $_ -and $_ -notin $known }
    }
    if ($new) { $env:Path = (@($env:Path) + $new) -join ";" }
}

function Test-Python {
    param([string]$Program)
    if (-not (Test-Program $Program)) { return $false }
    $null = Invoke-Quietly { & $Program -c "import sys; sys.exit(sys.version_info < (3, 11))" }
    return $LASTEXITCODE -eq 0
}

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  snflwr.ai" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

Add-NewPrograms
New-Item -ItemType Directory -Force -Path data, logs | Out-Null

# ---------------------------------------------------------------------------
# Python and its packages
# ---------------------------------------------------------------------------

# The folder is there but doesn't work when the Python that made it was removed.
$python = Join-Path $ScriptDir "venv\Scripts\python.exe"
if (-not (Test-Python $python)) {
    # Without Python, Windows has a "python" that only opens the Microsoft Store.
    if (-not (Test-Python "python")) {
        Stop-WithError "Python 3.11 or newer is not installed.",
            "Run .\setup.bat first. It installs what snflwr.ai needs."
    }
    Write-Host "Creating the Python environment..." -ForegroundColor Yellow
    python -m venv --clear venv
    if ($LASTEXITCODE -ne 0) { Stop-WithError "The folder venv could not be made." }
}

& $python scripts/install_packages.py
if ($LASTEXITCODE -ne 0) { exit 1 }

# ---------------------------------------------------------------------------
# Settings and database
# ---------------------------------------------------------------------------

# Secrets that this install lacks are made once, before the database is
& $python scripts/start_settings.py
if ($LASTEXITCODE -ne 0) { exit 1 }

$database = Invoke-Quietly { & $python -c "from config import system_config; print(system_config.DB_PATH)" } |
    Select-Object -Last 1
if (-not $database) { Stop-WithError "The settings in the file .env can't be read." }
if (-not (Test-Path -LiteralPath $database)) {
    Write-Host "Creating the database..." -ForegroundColor Yellow
    & $python -m database.init_db
    if ($LASTEXITCODE -ne 0) { Stop-WithError "The database could not be made." }
}

Get-Content ".env" -Encoding UTF8 | ForEach-Object {
    # The email settings can be quoted, and Python reads them from the file itself.
    if ($_ -match "^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$" -and $Matches[1] -notlike "SMTP_*") {
        $name, $value = $Matches[1], $Matches[2]
        if ($value -match "^(['`"])(.*)\1$") { $value = $Matches[2] }
        [Environment]::SetEnvironmentVariable($name, $value, "Process")
    }
}

# A step of the setup: do it and stop
if ($Setup) {
    $homeSetup = "scripts/home_setup.py"
    if ($Setup -eq "confirm-safety-contact") {
        & $python $homeSetup confirm-contact --api-container=
        exit $LASTEXITCODE
    }
    if ($Setup -eq "setup-email") {
        & $python $homeSetup email --env-file .env --force
        if ($LASTEXITCODE -ne 0) { exit 1 }
        & $python $homeSetup contact --env-file .env --api-container=
    } else {
        & $python $homeSetup contact --env-file .env --api-container= --force
    }
    if ($LASTEXITCODE -ne 0) { exit 1 }
    Write-Host ""
    Write-Host "snflwr.ai reads these settings when it starts. If it is running, press Ctrl+C in"
    Write-Host "its window first. Then run $env:SNFLWR_SETUP_COMMAND"
    exit 0
}

if ($env:REDIS_ENABLED -eq "true") {
    $answer = if (Test-Program "redis-cli") { Invoke-Quietly { redis-cli ping } }
    if ($answer -ne "PONG") {
        Write-Host "WARNING: Redis is not running. Continuing without it." -ForegroundColor Yellow
        $env:REDIS_ENABLED = "false"
    }
}

# ---------------------------------------------------------------------------
# What this computer can run. Asked before anything large is downloaded.
# ---------------------------------------------------------------------------

$vramGB = 0
if (Test-Program "nvidia-smi") {
    $vramMB = Invoke-Quietly { nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits } |
        Select-Object -First 1
    if ($vramMB -match "^\s*(\d+)") { $vramGB = [math]::Floor([double]$Matches[1] / 1024) }
}

# The installer writes the certified tutor's own name into .env. That is no choice of
# another model: the registry still says what the tutor is built from.
if ($env:OLLAMA_DEFAULT_MODEL) {
    Invoke-Quietly { & $python scripts/certified_tutor.py --is-certified $env:OLLAMA_DEFAULT_MODEL }
    if ($LASTEXITCODE -eq 0) { $env:OLLAMA_DEFAULT_MODEL = "" }
}
$chatModel = $env:BASE_MODEL
if (-not $chatModel -and $env:OLLAMA_DEFAULT_MODEL -ne "snflwr.ai") {
    $chatModel = $env:OLLAMA_DEFAULT_MODEL
}
$tutorModel = "snflwr.ai"

# The model for tutoring and its window, from the list of models that passed the tests.
function Get-CertifiedTutor {
    param([string[]]$Options)
    $answer = Invoke-Quietly { & $python scripts/certified_tutor.py --vram-gb $vramGB --format tsv @Options }
    if ($LASTEXITCODE -eq 0 -and $answer) { return $answer -split "`t" }
    if ($answer) { Stop-WithError $answer }
    Stop-WithError "The list of tested tutors could not be read.",
        "To see why, run: venv\Scripts\python scripts\certified_tutor.py"
}

if ($chatModel) {
    Write-Host "The tutor stays off: your settings name the model '$chatModel', and only the" -ForegroundColor Yellow
    Write-Host "certified tutor may teach. To use it, delete the lines that begin with BASE_MODEL=" -ForegroundColor Yellow
    Write-Host "and OLLAMA_DEFAULT_MODEL= from .env and start again." -ForegroundColor Yellow
} else {
    $null = Get-CertifiedTutor
}

# ---------------------------------------------------------------------------
# Docker, for the chat page
# ---------------------------------------------------------------------------

function Test-Docker {
    $null = Invoke-Quietly { docker info }
    return $LASTEXITCODE -eq 0
}

if (-not (Test-Program "docker")) {
    Stop-WithError "Docker Desktop is not installed. The chat page needs it.",
        "Run .\setup.bat, or get it from https://www.docker.com/products/docker-desktop/",
        "Then restart the computer and start snflwr.ai again."
}
if (-not (Test-Docker)) {
    Write-Host "Starting Docker Desktop. This can take a few minutes..." -ForegroundColor Yellow
    Write-Host "The first time, it asks you to accept its terms in a window of its own."
    foreach ($folder in "$env:ProgramFiles\Docker\Docker", "$env:LOCALAPPDATA\Docker",
        "$env:LOCALAPPDATA\Programs\DockerDesktop") {
        $desktop = Join-Path $folder "Docker Desktop.exe"
        if (Test-Path -LiteralPath $desktop) {
            Start-Process -FilePath $desktop
            break
        }
    }
    $giveUp = (Get-Date).AddMinutes(4)
    while (-not (Test-Docker)) {
        if ((Get-Date) -gt $giveUp) {
            Stop-WithError "Docker Desktop is not running.",
                "Open it from the Start menu, wait until it says that the engine is running,",
                "and start snflwr.ai again. After it was installed, the computer has to be",
                "restarted once."
        }
        Start-Sleep -Seconds 3
    }
}
$null = Invoke-Quietly { docker compose version }
if ($LASTEXITCODE -ne 0) {
    Stop-WithError "This Docker has no Compose. Please install the newest Docker Desktop:",
        "https://www.docker.com/products/docker-desktop/"
}
Write-Host "Docker is running" -ForegroundColor Green

# ---------------------------------------------------------------------------
# Ollama and the models
# ---------------------------------------------------------------------------

if (-not (Test-Program "ollama")) {
    if (-not (Test-Program "winget")) {
        Stop-WithError "Ollama is not installed.",
            "Get it from https://ollama.com/download/windows and start snflwr.ai again."
    }
    Write-Host "Installing Ollama, which runs the AI models..." -ForegroundColor Yellow
    winget install Ollama.Ollama -e --accept-source-agreements --accept-package-agreements
    Add-NewPrograms
    if (-not (Test-Program "ollama")) {
        Stop-WithError "Ollama could not be installed.",
            "Get it from https://ollama.com/download/windows and start snflwr.ai again."
    }
}

$ollamaTags = "http://127.0.0.1:11434/api/tags"
if (-not (Test-Address $ollamaTags)) {
    Write-Host "Starting Ollama..." -ForegroundColor Yellow
    # Room for the tutor on the card and the two safety models on the processor.
    if (-not $env:OLLAMA_MAX_LOADED_MODELS) { $env:OLLAMA_MAX_LOADED_MODELS = "3" }
    if (-not $env:OLLAMA_KEEP_ALIVE) { $env:OLLAMA_KEEP_ALIVE = "30m" }
    # Students cannot send images, and the tutor's image reader does not fit on
    # a 24 GB card next to it.
    if (-not $env:LLAMA_ARG_MMPROJ_OFFLOAD) { $env:LLAMA_ARG_MMPROJ_OFFLOAD = "false" }

    $ollamaApp = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
    if (Test-Path -LiteralPath $ollamaApp) {
        Start-Process -FilePath $ollamaApp -WindowStyle Hidden
    } else {
        Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden
    }
    $giveUp = (Get-Date).AddMinutes(1)
    while (-not (Test-Address $ollamaTags)) {
        if ((Get-Date) -gt $giveUp) {
            Stop-WithError "Ollama doesn't start.", "Open it from the Start menu and start snflwr.ai again."
        }
        Start-Sleep -Seconds 1
    }
}
Write-Host "Ollama is running" -ForegroundColor Green

if (-not $chatModel) {
    # The tutor also has to fit in the card memory that is free right now. Idle models left
    # in this Ollama don't count against it: Ollama would unload them to load the tutor.
    foreach ($attempt in 1..5) {
        $loaded = @(Invoke-Quietly { ollama ps } | Select-Object -Skip 1 |
                ForEach-Object { ($_ -split "\s+")[0] } | Where-Object { $_ })
        if (-not $loaded) { break }
        foreach ($name in $loaded) { $null = Invoke-Quietly { ollama stop $name } }
        Start-Sleep -Seconds 2
    }
    $window = if ($env:INFERENCE_NUM_CTX -match "^\d+$") { $env:INFERENCE_NUM_CTX } else { "0" }
    # The API sends INFERENCE_NUM_CTX, and the tutor below is built with it.
    $tutorModel, $chatModel, $env:INFERENCE_NUM_CTX = Get-CertifiedTutor "--check-free", "--current-num-ctx", $window
}
$env:BASE_MODEL = $chatModel
$env:OLLAMA_DEFAULT_MODEL = $tutorModel

$installed = @(Invoke-Quietly { ollama list } | ForEach-Object { ($_ -split "\s+")[0] })

# True if the model is here or could be downloaded.
function Get-Model {
    param([string]$Name)
    if ($Name -in $installed) { return $true }
    Write-Host "Downloading the model $Name. This can take a while..." -ForegroundColor Yellow
    ollama pull $Name | Out-Host
    return $LASTEXITCODE -eq 0
}

if (-not (Get-Model $chatModel)) {
    Stop-WithError "The tutor's model could not be downloaded.",
        "Check your connection and disk space, and start snflwr.ai again. It goes on where it stopped."
}

# Build the tutor again each time, so that an update brings its new instructions.
Write-Host "Preparing the tutor..." -ForegroundColor Green
$instructions = Get-Content "models\Snflwr_AI_Kids.modelfile" -Encoding UTF8
$instructions = $instructions -replace "^FROM .*", "FROM $chatModel"
if ($env:INFERENCE_NUM_CTX -match "^\d+$") {
    $instructions = $instructions -replace "^PARAMETER num_ctx .*", "PARAMETER num_ctx $env:INFERENCE_NUM_CTX"
}
# gemma4 brings `PARAMETER num_gpu 0` along, which would leave the tutor on the processor,
# about 20 times slower. Computed, because a card that is too small can't take every layer.
$layers = Invoke-Quietly {
    & $python -c "import sys; from resource_detection import recommend_num_gpu; print(recommend_num_gpu(sys.argv[1], vram_gb=float(sys.argv[2])))" $chatModel $vramGB
} | Select-Object -Last 1
if ($layers -match "^\d+$") { $instructions += "PARAMETER num_gpu $layers" }

$modelfile = [System.IO.Path]::GetTempFileName()
try {
    [System.IO.File]::WriteAllText($modelfile, ($instructions -join "`n") + "`n", $utf8)
    $null = Invoke-Quietly { ollama create $tutorModel -f $modelfile }
    if ($LASTEXITCODE -ne 0) {
        Stop-WithError "The tutor could not be prepared.",
            "Start snflwr.ai again. If it happens again, open Ollama and look for an update."
    }
} finally {
    Remove-Item -LiteralPath $modelfile -Force -ErrorAction SilentlyContinue
}

if ($env:ENABLE_SAFETY_MODEL -eq "true") {
    # One checks every message, the other notices a child telling us about abuse,
    # grooming or self-harm.
    $safetyModel = if ($env:SAFETY_MODEL) { $env:SAFETY_MODEL } else { "granite4.1-guardian:8b-q4_K_M" }
    $disclosureModel = if ($env:DISCLOSURE_MODEL) { $env:DISCLOSURE_MODEL } else { "gemma4:e4b" }
    $env:DISCLOSURE_MODEL = $disclosureModel
    foreach ($model in $safetyModel, $disclosureModel) {
        if (-not (Get-Model $model)) {
            Stop-WithError "The safety model $model could not be downloaded.",
                "Without it, what a child writes can't be checked. Check your connection and disk",
                "space, and start snflwr.ai again. It goes on where it stopped."
        }
    }
}

# ---------------------------------------------------------------------------
# The server
# ---------------------------------------------------------------------------

# End a server that is still running from before, and stop if another program has the port
& $python scripts/free_port.py 39150 --stop-earlier-snflwr
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "Starting the server..." -ForegroundColor Green
# Nothing else here makes backups or deletes data that is past its retention period.
$env:MAINTENANCE_IN_API = "true"
# Only this computer reaches the API. For other devices use deploy.sh, with HTTPS.
$env:API_HOST = "127.0.0.1"
$env:BACKUP_IN_API = "true"
$env:OWUI_CONTAINER = "open-webui"
$apiProcess = Start-Process -FilePath $env:ComSpec -WorkingDirectory $ScriptDir -WindowStyle Hidden -PassThru `
    -ArgumentList '/d /c "venv\Scripts\python.exe -m api.server > logs\api.log 2>&1"'

$composeFile = "frontend\open-webui\docker-compose.yaml"

# Run docker compose and show what it says. $LASTEXITCODE says whether it worked.
function Invoke-Compose {
    param([string[]]$Options)
    $ErrorActionPreference = "Continue"
    & docker compose -f $composeFile @Options 2>&1 | ForEach-Object { Write-Host "$_" }
}

# The server has a process of its own for each worker, and they outlive the first one
function Stop-Everything {
    $null = Invoke-Quietly { taskkill /F /T /PID $apiProcess.Id }
    Invoke-Compose "down"
}

$running = $false
try {
    $giveUp = (Get-Date).AddMinutes(3)
    while (-not (Test-Address "http://127.0.0.1:39150/health")) {
        if ($apiProcess.HasExited -or (Get-Date) -gt $giveUp) {
            Get-Content "logs\api.log" -Tail 20 -Encoding UTF8 -ErrorAction SilentlyContinue | Out-Host
            Stop-WithError "The server doesn't start. Its last messages are above.",
                "All of them are in $ScriptDir\logs\api.log"
        }
        Start-Sleep -Seconds 1
    }
    Write-Host "The server is running" -ForegroundColor Green

    # What is left of the chat page if the computer was switched off
    $null = Invoke-Quietly { docker rm -f open-webui }
    # Up to 1.6.1 Git gave this script Windows line ends, and an update leaves it like that.
    # The Linux in the container stops at them.
    $chatPageStart = Join-Path $ScriptDir "enterprise\open-webui-start.sh"
    $lines = [System.IO.File]::ReadAllText($chatPageStart)
    if ($lines.Contains("`r")) {
        [System.IO.File]::WriteAllText($chatPageStart, $lines.Replace("`r", ""), $utf8)
    }
    # Another program may have the chat page's port. It is not ours to stop.
    & $python scripts/free_port.py 3000
    if ($LASTEXITCODE -ne 0) { exit 1 }

    Write-Host "Starting the chat page. The first time, it is downloaded..." -ForegroundColor Green
    foreach ($attempt in 1..3) {
        Invoke-Compose "up", "-d"
        if ($LASTEXITCODE -eq 0) { break }
        if ($attempt -eq 3) {
            Stop-WithError "The chat page doesn't start. What Docker says is above.",
                "Check your connection and disk space, and start snflwr.ai again."
        }
        Start-Sleep -Seconds 5
    }
    $giveUp = (Get-Date).AddMinutes(5)
    while (-not (Test-Address "http://127.0.0.1:3000/health")) {
        if ((Get-Date) -gt $giveUp) {
            Invoke-Compose "logs", "--tail", "20"
            Stop-WithError "The chat page doesn't answer. Its last messages are above."
        }
        Start-Sleep -Seconds 2
    }
    Write-Host "The chat page is running" -ForegroundColor Green

    # The first account on the chat page becomes the owner's, so it is made right away.
    & $python scripts/home_setup.py owner --webui-url http://localhost:3000 `
        --api-url http://localhost:39150 --no-gateway
    $ownerMissing = $LASTEXITCODE -eq 3
    $running = $true

    Write-Host ""
    Write-Host "==========================================" -ForegroundColor Cyan
    Write-Host "  snflwr.ai is running!" -ForegroundColor Green
    Write-Host "==========================================" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "  Chat page:        http://localhost:3000" -ForegroundColor Green
    Write-Host "  Parent dashboard: http://localhost:39150/dashboard"
    Write-Host "  Admin page:       http://localhost:39150/admin"
    Write-Host "  Messages:         $ScriptDir\logs\api.log"
    Write-Host ""
    if ($ownerMissing) {
        Write-Host "Nobody owns this snflwr.ai yet. Create the owner account now, on the chat page or" -ForegroundColor Yellow
        Write-Host "the parent dashboard. Whoever does it first on this computer becomes the owner." -ForegroundColor Yellow
        Write-Host ""
    }
    if (-not (Select-String -Path ".env" -Pattern "^SMTP_ENABLED=true" -Quiet)) {
        Write-Host "Email is off, so no alert reaches you and children under 13 can't chat." -ForegroundColor Yellow
        Write-Host "Turn it on: $env:SNFLWR_SETUP_COMMAND --setup-email" -ForegroundColor Yellow
        Write-Host ""
    }

    if ($Headless) {
        Write-Host "Leave this window open. To stop snflwr.ai, use the window with the stop button."
        $apiProcess.WaitForExit()
        Stop-WithError "The server ended.", "Its messages are in $ScriptDir\logs\api.log"
    }
    Write-Host "Leave this window open. Press Ctrl+C to stop snflwr.ai."
    Write-Host ""
    try { Start-Process "http://localhost:3000" } catch { }  # no browser
    Get-Content "logs\api.log" -Wait -Encoding UTF8
} finally {
    if ($running) { Write-Host "Stopping snflwr.ai. This takes a few seconds..." -ForegroundColor Yellow }
    Stop-Everything
    if ($running) { Write-Host "snflwr.ai is stopped." -ForegroundColor Green }
}
