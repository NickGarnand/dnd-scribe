# DND Session Scribe: guided setup for Windows.
# Easiest: double-click Setup.bat in the main folder. Safe to run again.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$Root = Get-Location
$EnvFile = Join-Path $Root ".env"

function Bold($t) { Write-Host $t -ForegroundColor White }
function Ok($t)   { Write-Host "  [OK] $t" -ForegroundColor Green }
function Info($t) { Write-Host "  $t" }
function Fail($t) { Write-Host "  [X] $t" -ForegroundColor Red; Read-Host "Press Enter to close"; exit 1 }
# Any unexpected error would otherwise close the window before the user can read it.
trap { Fail "Setup stopped unexpectedly: $($_.Exception.Message)" }

# Run a native command with stderr tolerated. Under "Stop", Windows PowerShell 5.1
# turns any redirected stderr line into a fatal error, even when the exit code is fine
# (for example "docker info" when Docker Desktop is installed but not running).
function Invoke-Native([scriptblock]$Command) {
  $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
  try { & $Command } finally { $ErrorActionPreference = $prev }
}

function Get-EnvValue($key) {
  if (-not (Test-Path $EnvFile)) { return "" }
  $line = Get-Content $EnvFile | Where-Object { $_ -match "^$key=" } | Select-Object -First 1
  if ($line) { return $line.Substring($key.Length + 1) } else { return "" }
}
function Set-EnvValue($key, $value) {
  $lines = @(Get-Content $EnvFile)
  $found = $false
  $lines = $lines | ForEach-Object { if ($_ -match "^$key=") { $found = $true; "$key=$value" } else { $_ } }
  if (-not $found) { $lines += "$key=$value" }
  # UTF-8 without BOM so both Python and Node read it cleanly.
  [System.IO.File]::WriteAllLines($EnvFile, $lines, (New-Object System.Text.UTF8Encoding $false))
}
function Ask($key, $question, [switch]$Secret) {
  if (Get-EnvValue $key) { Ok "$key is already set"; return }
  if ($Secret) {
    $s = Read-Host "  $question" -AsSecureString
    $value = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
  } else { $value = Read-Host "  $question" }
  $value = $value.Trim()
  if ($value) { Set-EnvValue $key $value }
}

Bold "DND Session Scribe setup"
Write-Host ""
if (-not (Test-Path $EnvFile)) { Copy-Item ".env.example" $EnvFile; Ok "Created .env" }

Bold "1. Discord bot  (guide: docs\discord-setup.md, about 5 minutes)"
Ask "DISCORD_CLIENT_ID" "Application ID"
Ask "DISCORD_TOKEN" "Bot token (hidden while you type)" -Secret
Ask "DISCORD_DEV_GUILD_ID" "Your server ID (optional, makes /scribe appear instantly; Enter to skip)"
Write-Host ""
Bold "2. Claude  (create a key at https://console.anthropic.com/settings/keys)"
Ask "ANTHROPIC_API_KEY" "Anthropic API key (hidden)" -Secret
Write-Host ""

Bold "3. Google Drive (optional)"
$mode = Get-EnvValue "DRIVE_MODE"
if (-not $mode -or $mode -eq "off") {
  # Google Drive for Desktop usually mounts as G:\My Drive (another letter is possible).
  $drive = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "My Drive" } |
    Where-Object { Test-Path $_ } | Select-Object -First 1
  if ($drive) {
    $yn = Read-Host "  Found Google Drive at '$drive'. Save recaps there? [Y/n]"
    if ($yn -ne "n") {
      Set-EnvValue "DRIVE_MODE" "folder"
      Set-EnvValue "DRIVE_FOLDER_PATH" ($drive -replace "\\", "/")
      Ok "Recaps will sync to Google Drive"
    }
  } else { Info "Google Drive for Desktop not found. Recaps are saved in data\library (see docs\google-drive.md)." }
} else { Ok "Google Drive is already configured ($mode)" }
Write-Host ""

if (-not (Get-EnvValue "INTERNAL_API_TOKEN")) {
  $bytes = New-Object byte[] 30; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  Set-EnvValue "INTERNAL_API_TOKEN" (([Convert]::ToBase64String($bytes)) -replace "[^A-Za-z0-9]", "")
}

Bold "4. Installing"
$runMode = Get-EnvValue "RUN_MODE"
if (-not $runMode) {
  $runMode = "native"
  if (Get-Command docker -ErrorAction SilentlyContinue) {
    Invoke-Native { docker info *> $null }
    if ($LASTEXITCODE -eq 0) { $runMode = "docker" }
    else { Info "Docker is installed but not running, so Scribe will run directly on this PC instead." }
  }
  Set-EnvValue "RUN_MODE" $runMode
}

if ($runMode -eq "docker") {
  Info "Docker found: building and starting both services (the first build takes a few minutes)..."
  Invoke-Native { docker compose up -d --build }
  if ($LASTEXITCODE -ne 0) { Fail "Docker couldn't start Scribe. Make sure Docker Desktop is running, then run Setup again." }
} else {
  if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Info "Installing uv (Python manager, from astral.sh)..."
    Invoke-Native { powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex" }
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { Fail "Couldn't install uv. Check your internet connection." }
  }
  Ok "uv installed"
  $nodeOk = $false
  if (Get-Command node -ErrorAction SilentlyContinue) { $nodeOk = ([int]((node -v).TrimStart("v").Split(".")[0]) -ge 22) }
  if (-not $nodeOk) {
    Info "Installing Node.js LTS with winget..."
    Invoke-Native { winget install --id OpenJS.NodeJS.LTS -e --accept-source-agreements --accept-package-agreements }
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Fail "Please install Node.js LTS from https://nodejs.org, then run Setup again." }
  }
  Ok "Node.js $(node -v)"

  $extras = @()
  $yn = Read-Host "  Also install the optional Whisper engine (more languages; ~1 GB more)? [y/N]"
  if ($yn -eq "y") { $extras = @("--extra", "whisper") }
  # AMD/Intel GPUs on Windows can speed up Parakeet through DirectML.
  $gpu = (Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name) -join ", "
  if ($gpu -match "AMD|Radeon|Intel\(R\) Arc") {
    $yn = Read-Host "  Found '$gpu'. Use it to speed up transcription (DirectML)? [Y/n]"
    if ($yn -ne "n") { $extras += @("--extra", "directml") }
  } elseif ($gpu -match "NVIDIA") {
    $yn = Read-Host "  Found '$gpu'. Use it to speed up transcription (CUDA)? [Y/n]"
    if ($yn -ne "n") { $extras += @("--extra", "gpu") }
  }
  Push-Location scribe; Invoke-Native { uv sync --no-dev @extras }; $code = $LASTEXITCODE; Pop-Location
  if ($code -ne 0) { Fail "Installing the Python part failed. See the error above." }
  Push-Location recorder; Invoke-Native { npm ci --no-audit --no-fund; if ($LASTEXITCODE -eq 0) { npm run build } }; $code = $LASTEXITCODE; Pop-Location
  if ($code -ne 0) { Fail "Installing the Discord bot failed. See the error above." }
  Ok "Installed"
}
Write-Host ""

Bold "5. Checking the setup"
if ($runMode -eq "docker") { Invoke-Native { docker compose exec -T scribe scribe doctor } } else { Push-Location scribe; Invoke-Native { uv run --no-dev scribe doctor }; Pop-Location }
Write-Host ""

$clientId = Get-EnvValue "DISCORD_CLIENT_ID"
Bold "All set!"
Info "Invite the bot to your server (once):"
Info "  https://discord.com/oauth2/authorize?client_id=$clientId&scope=bot%20applications.commands&permissions=1051648"
Info "Start Scribe any time by double-clicking Start.bat"
Read-Host "Press Enter to close"
