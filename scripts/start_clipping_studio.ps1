param([int]$PreferredPort = 5002)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$expectedVersion = 'phase8.1.2'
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

$port = $PreferredPort
$existing = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($existing) {
  $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($existing.OwningProcess)" -ErrorAction SilentlyContinue
  $belongsToCurrentProject = $owner -and $owner.ExecutablePath -eq $python -and $owner.CommandLine -like "*$appPath*"
  if ($belongsToCurrentProject) {
    $url = "http://127.0.0.1:$port"
    try { $health = Invoke-RestMethod "$url/api/health" -TimeoutSec 1 } catch { $health = $null }
    if ($health -and $health.version -eq $expectedVersion -and $health.instance_id -eq $expectedInstanceId) {
      Write-Host "Clipping Studio $expectedVersion is already running at $url (PID $($existing.OwningProcess))."
      Start-Process $url
      exit 0
    }
    Write-Warning "Port $port has an outdated or identity-mismatched Clipping Studio instance; it will not be stopped."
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
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Milliseconds 300
  try { $health = Invoke-RestMethod "$url/api/health" -TimeoutSec 1; if ($health.ok -and $health.version -eq $expectedVersion -and $health.instance_id -eq $expectedInstanceId) { Write-Host "Clipping Studio $expectedVersion running at $url"; Start-Process $url; exit 0 } } catch { }
}
throw "Clipping Studio did not become ready. Check $log (PID $($process.Id))."
