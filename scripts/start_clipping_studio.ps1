param([int]$PreferredPort = 5002)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$expectedVersion = 'phase8.1'
Set-Location -LiteralPath $projectRoot

function Test-PortFree([int]$Port) {
  return -not (Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

$port = $PreferredPort
$existing = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($existing) {
  $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($existing.OwningProcess)" -ErrorAction SilentlyContinue
  $belongsToStudio = $owner -and (($owner.CommandLine -like '*clipping-studio*') -or ($owner.CommandLine -like '*app.py*'))
  if ($belongsToStudio) {
    $url = "http://127.0.0.1:$port"
    try { $health = Invoke-RestMethod "$url/api/health" -TimeoutSec 1 } catch { $health = $null }
    if ($health -and $health.version -eq $expectedVersion) {
      Write-Host "Clipping Studio $expectedVersion is already running at $url (PID $($existing.OwningProcess))."
      Start-Process $url
      exit 0
    }
    Write-Warning "Port $port has an outdated or unverified Clipping Studio instance; it will not be stopped."
  }
  Write-Warning "Port $port is occupied by an unverified process; it will not be stopped."
  do { $port++ } until (Test-PortFree $port)
}

$env:CLIPPING_STUDIO_PORT = "$port"
$python = (Get-Command python -ErrorAction Stop).Source
$log = Join-Path $projectRoot 'output\launcher.log'
$errLog = Join-Path $projectRoot 'output\launcher-error.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
$process = Start-Process -FilePath $python -ArgumentList 'app.py' -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput $log -RedirectStandardError $errLog -PassThru
$url = "http://127.0.0.1:$port"
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Milliseconds 300
  try { $health = Invoke-RestMethod "$url/api/health" -TimeoutSec 1; if ($health.ok) { Write-Host "Clipping Studio $($health.version) running at $url"; Start-Process $url; exit 0 } } catch { }
}
throw "Clipping Studio did not become ready. Check $log (PID $($process.Id))."
