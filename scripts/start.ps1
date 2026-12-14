# Start DND Session Scribe on Windows (double-click Start.bat). Close the window or press Ctrl+C to stop.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path ".env")) { Write-Host "Run Setup.bat first."; Read-Host; exit 1 }
$envLines = Get-Content ".env"
# Setup writes RUN_MODE only once it reaches the install step, so its absence means Setup
# didn't finish. Without this check, Node fails later with a confusing MODULE_NOT_FOUND.
if (-not ($envLines -match "^RUN_MODE=.+")) {
  Write-Host "Setup hasn't finished yet. Double-click Setup.bat first, then run Start.bat again." -ForegroundColor Yellow
  Read-Host "Press Enter to close"; exit 1
}
function Get-EnvValue($k) { $l = $envLines | Where-Object { $_ -match "^$k=" } | Select-Object -First 1; if ($l) { $l.Substring($k.Length + 1) } else { "" } }
$port = Get-EnvValue "WEB_PORT"; if (-not $port) { $port = "8000" }
$url = "http://localhost:$port"

if ((Get-EnvValue "RUN_MODE") -eq "docker") {
  docker compose up -d
  Start-Process $url
  Write-Host "Scribe is running at $url. Stop it with: docker compose down"
  exit 0
}

$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
if (-not (Test-Path "recorder\dist\index.js")) {
  Write-Host "The Discord recorder isn't built yet. Double-click Setup.bat to finish installing, then run Start.bat again." -ForegroundColor Yellow
  Read-Host "Press Enter to close"; exit 1
}
Write-Host "Starting the Discord recorder and Scribe... (close this window or press Ctrl+C to stop)"
$recorder = Start-Process node -ArgumentList "dist/index.js" -WorkingDirectory "recorder" -NoNewWindow -PassThru
try {
  Start-Job -ScriptBlock { param($u) Start-Sleep 4; Start-Process $u } -ArgumentList $url | Out-Null
  Push-Location scribe
  uv run --no-dev scribe serve
} finally {
  Pop-Location
  # Ask the recorder to stop cleanly so audio files are finished, then make sure it's gone.
  if (-not $recorder.HasExited) { Stop-Process -Id $recorder.Id -ErrorAction SilentlyContinue }
}
