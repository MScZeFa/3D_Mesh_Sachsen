Param(
  [string]$Config = (Join-Path (Split-Path -Parent $PSScriptRoot) "mesh_jobs.json"),
  [string[]]$Job = @(),
  [switch]$ListJobs,
  [switch]$ForceExtract,
  [switch]$ForceService
)

$ErrorActionPreference = "Stop"

$Py = Get-Command py -ErrorAction SilentlyContinue
if (-not $Py) { $Py = Get-Command python -ErrorAction SilentlyContinue }
if (-not $Py) { throw "Python not found on PATH (py/python)." }

$ScriptPath = Join-Path (Split-Path -Parent $PSScriptRoot) "eslpk_merge.py"
if (-not (Test-Path $ScriptPath)) { throw "Missing: $ScriptPath" }
if (-not (Test-Path $Config)) { throw "Missing config: $Config" }

$Args = @($ScriptPath, "--config", $Config)
if ($ListJobs) { $Args += "--list-jobs" }
foreach ($Item in $Job) {
  if ($Item) {
    $Args += "--job"
    $Args += $Item
  }
}
if ($ForceExtract) { $Args += "--force-extract" }
if ($ForceService) { $Args += "--force-service" }

Write-Host "CONFIG:  $Config"
if ($Job.Count -gt 0) {
  Write-Host "JOB:     $($Job -join ', ')"
}
else {
  Write-Host "JOB:     all configured jobs with matching SLPKs"
}
if ($ListJobs) { Write-Host "MODE:    list jobs" }
if ($ForceExtract) { Write-Host "EXTRACT: overwrite enabled" }
if ($ForceService) { Write-Host "SERVICE: overwrite enabled" }
Write-Host ""

& $Py.Source @Args
