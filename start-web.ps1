# Run the existing local installations. Keep credentials in the original services.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$frontend = Join-Path $root 'frontend-v2'
$manager = Join-Path (Split-Path -Parent $root) 'workbuddy-manager'
$upstream = Join-Path $manager 'upstream'
$logDir = Join-Path $root 'data\logs\web'
$node = (Get-Command node.exe -CommandType Application | Select-Object -First 1).Source

function Test-FqListener([int]$Port) {
    $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    return $Port -in $listeners.Port
}

function Start-FqService {
    param([string]$Name, [int]$Port, [string]$Directory, [string]$Executable,
          [string[]]$Arguments, [string]$HealthPath, [string]$Marker)
    $started = $null
    if (-not (Test-FqListener $Port)) {
        $params = @{
            FilePath = $Executable
            ArgumentList = $Arguments
            WorkingDirectory = $Directory
            WindowStyle = 'Hidden'
            PassThru = $true
            RedirectStandardOutput = Join-Path $logDir "$Name.out.log"
            RedirectStandardError = Join-Path $logDir "$Name.err.log"
        }
        $started = Start-Process @params
        if ($Name -eq 'wb2api') {
            [System.IO.File]::WriteAllText((Join-Path $Directory 'wb2api.pid'), [string]$started.Id)
        }
    }
    $url = "http://127.0.0.1:$Port$HealthPath"
    $until = [DateTime]::UtcNow.AddSeconds(40)
    do {
        if ($started -and $started.HasExited) { throw "$Name exited. See $logDir\$Name.err.log" }
        if (Test-FqListener $Port) {
            try {
                $page = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 3 -MaximumRedirection 0
                if ($page.StatusCode -eq 200 -and $page.Content -match $Marker) {
                    Write-Host "Ready: $Name ($Port)"
                    return
                }
            } catch {
                if (-not $started) { throw "Port $Port is busy. Could not verify $Name." }
            }
            if (-not $started) { throw "Port $Port is busy. Expected $Name." }
        }
        Start-Sleep -Milliseconds 400
    } while ([DateTime]::UtcNow -lt $until)
    throw "Timed out waiting for $Name. See $logDir"
}

$managerPython = Join-Path $manager '.venv\Scripts\python.exe'
$python = Join-Path $root '.venv\Scripts\python.exe'
$gateway = Join-Path $upstream 'wb2api.exe'
foreach ($path in @($python, $managerPython, $gateway, (Join-Path $frontend 'node_modules\vite\bin\vite.js'))) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing local dependency: $path" }
}
$settings = Get-Content -LiteralPath (Join-Path $upstream 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($settings.listen -ne '127.0.0.1:7863') { throw 'Expected a local WorkBuddy gateway on 127.0.0.1:7863.' }
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$env:PYTHONUTF8 = '1'
$env:BACKEND_HOST = '127.0.0.1'
$env:BACKEND_PORT = '8000'
Start-FqService 'wb2api' 7863 $upstream $gateway @('-config','config.json') '/healthz' '"(healthy|total|status)"'
Start-FqService 'workbuddy' 7864 $manager $managerPython @('-m','server.serve','--host','127.0.0.1','--port','7864','--env-file','.env') '/healthz' 'workbuddy-manager'
Start-FqService 'backend' 8000 $root $python @('frontend-v2/backend/app.py') '/' 'FuturesQuant API'
Start-FqService 'frontend' 3000 $frontend $node @('node_modules/vite/bin/vite.js','--host','127.0.0.1','--port','3000','--strictPort') '/' '<title>FuturesQuant'
Write-Host 'FuturesQuant   http://127.0.0.1:3000/'
Write-Host 'WorkBuddy      http://127.0.0.1:3000/#workbuddy'
