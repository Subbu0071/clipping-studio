param([int]$PreferredPort = 5002)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$expectedVersion = 'phase8.2'
$expectedHealthContract = 'phase8.2-project-trash-1'
Set-Location -LiteralPath $projectRoot
$appPath = Join-Path $projectRoot 'app.py'
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { (Get-Command python -ErrorAction Stop).Source }
$sha256 = [System.Security.Cryptography.SHA256]::Create()
try {
  $rootBytes = [System.Text.Encoding]::UTF8.GetBytes($projectRoot.ToLowerInvariant())
  $expectedInstanceId = ([System.BitConverter]::ToString($sha256.ComputeHash($rootBytes))).Replace('-', '').ToLowerInvariant().Substring(0, 16)
} finally {
  $sha256.Dispose()
}

function Test-PortFree([int]$Port) {
  return -not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Test-CurrentProjectProcess($ProcessId) {
  $candidate = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue
  if (-not $candidate) { return $false }
  return ($candidate.CommandLine -like "*$appPath*") -and ($candidate.CommandLine -like "*$python*")
}

function Get-ReadinessFailure([string]$BaseUrl, [int]$ExpectedPort) {
  $health = $null
  try { $health = Invoke-RestMethod "$BaseUrl/api/health" -TimeoutSec 3 }
  catch { return "health request failed" }
  if (-not $health.ok) { return "health.ok is not true" }
  if ($health.version -ne $expectedVersion) { return "version mismatch: expected $expectedVersion, got $($health.version)" }
  if ($health.health_contract -ne $expectedHealthContract) { return "health contract mismatch: expected $expectedHealthContract, got $($health.health_contract)" }
  if ($health.instance_id -ne $expectedInstanceId) { return "instance_id mismatch: expected $expectedInstanceId, got $($health.instance_id)" }
  if (-not ($health.PSObject.Properties.Name -contains 'port')) { return "health.port missing" }
  if ("$($health.port)" -ne "$ExpectedPort") { return "port mismatch: expected $ExpectedPort, got $($health.port)" }
  foreach ($path in @('/api/jobs', '/api/trash', '/api/storage/summary')) {
    try {
      $response = Invoke-WebRequest "$BaseUrl$path" -UseBasicParsing -TimeoutSec 3
      if ([int]$response.StatusCode -ne 200) { return "$path returned HTTP $($response.StatusCode)" }
    } catch { return "$path request failed" }
  }
  return $null
}

$port = $PreferredPort
$existing = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($existing) {
  $belongsToCurrentProject = Test-CurrentProjectProcess $existing.OwningProcess
  if ($belongsToCurrentProject) {
    $url = "http://127.0.0.1:$port"
    $reuseFailure = Get-ReadinessFailure $url $port
    if (-not $reuseFailure) {
      Write-Host "Clipping Studio $expectedVersion is already running at $url (PID $($existing.OwningProcess))."
      Start-Process $url
      exit 0
    }
    Write-Warning "Port $port is not reusable: $reuseFailure. It will not be stopped."
  } else {
    Write-Warning "Port $port is occupied by a process that is not this Clipping Studio project; it will not be stopped."
  }
  do { $port++ } until (Test-PortFree $port)
}

$env:CLIPPING_STUDIO_PORT = "$port"
$log = Join-Path $projectRoot 'output\launcher.log'
$errLog = Join-Path $projectRoot 'output\launcher-error.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
$process = Start-Process -FilePath $python -ArgumentList $appPath -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput $log -RedirectStandardError $errLog -PassThru
$url = "http://127.0.0.1:$port"
$lastReadinessFailure = $null
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 500
  $readinessFailure = Get-ReadinessFailure $url $port
  if (-not $readinessFailure) { Write-Host "Clipping Studio $expectedVersion running at $url"; Start-Process $url; exit 0 }
  if ($readinessFailure -ne $lastReadinessFailure) { Write-Warning "Readiness check: $readinessFailure"; $lastReadinessFailure = $readinessFailure }
}
throw "Clipping Studio did not become ready. Check $log (PID $($process.Id))."
