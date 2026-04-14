Param(
  [string]$Webroot = "",
  [string]$Service = "bf25-los2-torgau",
  [int]$Port = 8000
)

$ErrorActionPreference = "Stop"

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent (Split-Path -Parent $Here)
if (-not $Webroot) {
  $Webroot = Join-Path $RepoRoot "mesh-output\webroot"
}

$Py = Get-Command py -ErrorAction SilentlyContinue
if (-not $Py) { $Py = Get-Command python -ErrorAction SilentlyContinue }
if (-not $Py) { throw "Python not found on PATH (py/python)." }

$ServerScript = Join-Path $Here "i3s_dev_server.py"
if (-not (Test-Path $ServerScript)) { throw "Missing: $ServerScript" }

Write-Host "WEBROOT:  $Webroot"
Write-Host "SERVICE:  $Service"
Write-Host "SERVER:   http://127.0.0.1:$Port/"
Write-Host "I3S URL:  http://127.0.0.1:$Port/$Service/SceneServer"
Write-Host "BOUNDARY: http://127.0.0.1:$Port/__debug/project-boundaries/$Service.geojson"
Write-Host "VIEWER:   http://127.0.0.1:$Port/viewer/index.html"
Write-Host "DIRECT:   http://127.0.0.1:$Port/viewer/index.html?service=$Service"
Write-Host "VIEW+GR:  http://127.0.0.1:$Port/viewer/index.html?service=$Service&showBoundary=1"
Write-Host "STOP:     Ctrl+C"
Write-Host ""

& $Py.Source $ServerScript --webroot "$Webroot" --port $Port --host 127.0.0.1
