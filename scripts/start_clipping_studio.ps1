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

function Test-BrowserRestrictedPort([int]$Port) {
  $restricted = @(1,7,9,11,13,15,17,19,20,21,22,23,25,37,42,43,53,69,77,79,87,95,101,102,103,104,109,110,111,113,115,117,119,123,135,137,139,143,161,179,389,427,465,512,513,514,515,526,530,531,532,540,548,554,556,563,587,601,636,993,995,2049,3659,4045,5060,5061,6000,6566,6665,6666,6667,6668,6669,6697,10080)
  return $restricted -contains $Port
}

function Assert-BrowserSafePort([int]$Port) {
  if ($Port -lt 1024 -or $Port -gt 65535) { throw "Requested port $Port is invalid. Choose a TCP port between 1024 and 65535." }
  if (Test-BrowserRestrictedPort $Port) { throw "Requested port $Port is blocked by Chromium/browser safety rules. Choose a browser-safe port such as 5062." }
}

function Find-BrowserSafePort([int]$StartPort) {
  $candidate = $StartPort
  while ($candidate -le 65535) {
    if (-not (Test-BrowserRestrictedPort $candidate) -and (Test-PortFree $candidate)) { return $candidate }
    $candidate++
  }
  throw "No available browser-safe TCP port was found from $StartPort through 65535."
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

Assert-BrowserSafePort $PreferredPort

$stale = Get-NetTCPConnection -LocalPort 5060 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($stale -and (Test-CurrentProjectProcess $stale.OwningProcess)) {
  Write-Warning "Stopping verified stale Clipping Studio process $($stale.OwningProcess) on browser-restricted port 5060."
  Stop-Process -Id $stale.OwningProcess -Force -ErrorAction Stop
  Start-Sleep -Milliseconds 250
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
      try { Start-Process $url -ErrorAction Stop } catch { Write-Warning "Could not open the browser automatically: $($_.Exception.Message). Open $url manually." }
      exit 0
    }
    Write-Warning "Port $port is not reusable: $reuseFailure. It will not be stopped."
  } else {
    Write-Warning "Port $port is occupied by a process that is not this Clipping Studio project; it will not be stopped."
  }
  $port = Find-BrowserSafePort ($port + 1)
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
  if (-not $readinessFailure) { Write-Host "Clipping Studio $expectedVersion running at $url"; try { Start-Process $url -ErrorAction Stop } catch { Write-Warning "Could not open the browser automatically: $($_.Exception.Message). Open $url manually." }; exit 0 }
  if ($readinessFailure -ne $lastReadinessFailure) { Write-Warning "Readiness check: $readinessFailure"; $lastReadinessFailure = $readinessFailure }
}
throw "Clipping Studio did not become ready. Check $log (PID $($process.Id))."
