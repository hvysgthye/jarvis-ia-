[CmdletBinding()]
param(
    [switch]$WithClapSentinel,
    [switch]$RebuildFrontend,
    [switch]$NoDesktopAgent,
    [switch]$NoBrowser,
    [switch]$DryRun,
    [int]$ApiPort = 8000,
    [int]$UiPort = 3000,
    [int]$BridgePort = 8095
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$DataDir = Join-Path $RepoRoot "data"
$LogsDir = Join-Path $RepoRoot "logs"
$EnvFile = Join-Path $RepoRoot ".env"
$BridgeDir = Join-Path $RepoRoot "scripts\whatsapp_bridge"
$FrontendDir = Join-Path $RepoRoot "frontend"
$StandaloneDir = Join-Path $FrontendDir ".next\standalone"
$StandaloneServer = Join-Path $StandaloneDir "server.js"
$PidsFile = Join-Path $LogsDir "stack_pids.json"
$FallbackBridgeNodeModules = "C:\JARVIS\JARVIS IA\scripts\whatsapp_bridge\node_modules"

function Import-DotEnvSafe {
    param([string]$Path)
    if (-not (Test-Path $Path)) {
        return 0
    }
    $loaded = 0
    foreach ($rawLine in (Get-Content -Path $Path -Encoding UTF8)) {
        $line = $rawLine.Trim()
        if ([string]::IsNullOrWhiteSpace($line) -or $line.StartsWith("#")) {
            continue
        }
        if ($line -match '^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $key = $matches[1]
            $val = $matches[2].Trim()

            if ($val.StartsWith('"')) {
                if ($val -match '^"((?:[^"\\]|\\.)*)"(?:\s+#.*)?$') {
                    $val = $matches[1] -replace '\\"', '"' -replace '\\\\', '\'
                } else {
                    $val = $val.Trim('"')
                }
            } elseif ($val.StartsWith("'")) {
                if ($val -match "^'([^']*)'(?:\s+#.*)?$") {
                    $val = $matches[1]
                } else {
                    $val = $val.Trim("'")
                }
            } else {
                $val = ($val -replace '\s+#.*$', '').Trim()
            }

            if (-not (Test-Path "Env:$key")) {
                [Environment]::SetEnvironmentVariable($key, $val, "Process")
                $loaded += 1
            }
        }
    }
    return $loaded
}

function Test-TcpPort {
    param(
        [string]$HostName = "127.0.0.1",
        [int]$Port,
        [int]$TimeoutMs = 700
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($HostName, $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if ($ok -and $client.Connected) {
            $client.EndConnect($iar) | Out-Null
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Resolve-PythonExe {
    $candidates = @(
        (Join-Path $RepoRoot ".venv\Scripts\python.exe"),
        (Join-Path $RepoRoot "venv\Scripts\python.exe")
    )
    foreach ($cand in $candidates) {
        if (Test-Path $cand) {
            return $cand
        }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    throw "No se encontró el ejecutable de Python en PATH ni en .venv."
}

function Resolve-NodeExe {
    $preferred = "C:\Program Files\nodejs\node.exe"
    if (Test-Path $preferred) {
        return $preferred
    }
    $cmd = Get-Command node -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    throw "No se encontró node.exe."
}

function Resolve-OllamaExe {
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    $fallback = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (Test-Path $fallback) {
        return $fallback
    }
    return $null
}

function Start-TrackedProcess {
    param(
        [string]$Name,
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$WorkingDirectory,
        [hashtable]$EnvOverrides = @{},
        [string]$LogsPath
    )
    $outLog = Join-Path $LogsPath "$Name.out.log"
    $errLog = Join-Path $LogsPath "$Name.err.log"

    $saved = @{}
    foreach ($k in $EnvOverrides.Keys) {
        if (Test-Path "Env:$k") {
            $saved[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
        } else {
            $saved[$k] = $null
        }
        [Environment]::SetEnvironmentVariable($k, [string]$EnvOverrides[$k], "Process")
    }

    $QuotedArgs = @(
        foreach ($arg in $ArgumentList) {
            if ($null -ne $arg -and $arg -match '\s' -and -not ($arg.StartsWith('"') -and $arg.EndsWith('"'))) {
                "`"$arg`""
            } else {
                $arg
            }
        }
    )

    try {
        $proc = Start-Process `
            -FilePath $FilePath `
            -ArgumentList $QuotedArgs `
            -WorkingDirectory $WorkingDirectory `
            -WindowStyle Hidden `
            -RedirectStandardOutput $outLog `
            -RedirectStandardError $errLog `
            -PassThru
    } finally {
        foreach ($k in $saved.Keys) {
            [Environment]::SetEnvironmentVariable($k, $saved[$k], "Process")
        }
    }

    return [pscustomobject]@{
        name = $Name
        pid = $proc.Id
        started_at = (Get-Date).ToString("o")
        executable = $FilePath
        args = ($ArgumentList -join " ")
        working_dir = $WorkingDirectory
        stdout_log = $outLog
        stderr_log = $errLog
    }
}

function Stop-ExistingJarvisProcesses {
    param(
        [string]$RepoRootPath,
        [string]$ManifestPath,
        [switch]$StopDesktopAgent
    )
    $stoppedIds = New-Object System.Collections.Generic.HashSet[int]

    if (Test-Path -LiteralPath $ManifestPath) {
        try {
            $prevManifest = Get-Content -Path $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
            foreach ($p in @($prevManifest.processes)) {
                $pName = [string]$p.name
                if (-not $StopDesktopAgent -and $pName -eq "jarvis-desktop") {
                    continue
                }
                if ($pName -eq "ollama") {
                    continue
                }
                $procId = 0
                if ([int]::TryParse([string]$p.pid, [ref]$procId) -and $procId -gt 0 -and $procId -ne $PID) {
                    $existing = Get-Process -Id $procId -ErrorAction SilentlyContinue
                    if ($existing) {
                        Write-Host "[STACK] Deteniendo instancia previa '$pName' (PID $procId)..."
                        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                        [void]$stoppedIds.Add($procId)
                    }
                }
            }
        } catch {
            Write-Verbose "No se pudo leer stack_pids.json previo: $_"
        }
    }

    try {
        $allProcs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue
        foreach ($proc in $allProcs) {
            $procId = [int]$proc.ProcessId
            if ($procId -le 0 -or $procId -eq $PID -or $stoppedIds.Contains($procId)) {
                continue
            }
            $cmd = [string]$proc.CommandLine
            if ([string]::IsNullOrWhiteSpace($cmd)) {
                continue
            }
            $isApi = ($cmd -match '-m\s+jarvis\s+serve') -or ($cmd -match 'jarvis\.gateway\.api')
            $isUi = $cmd -like "*frontend\.next\standalone\server.js*"
            $isBridge = $cmd -like "*scripts\whatsapp_bridge\server.js*"
            $isDesktop = $StopDesktopAgent -and ($cmd -match '-m\s+jarvis_desktop')
            if ($isApi -or $isUi -or $isBridge -or $isDesktop) {
                Write-Host "[STACK] Deteniendo proceso residual (PID $procId)..."
                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                [void]$stoppedIds.Add($procId)
            }
        }
    } catch {
        Write-Verbose "No se pudo enumerar procesos Win32_Process: $_"
    }

    if ($stoppedIds.Count -gt 0) {
        Start-Sleep -Milliseconds 700
    }
}

function Test-DesktopAgentRunning {
    try {
        $procs = Get-CimInstance Win32_Process -Filter "name='python.exe' OR name='pythonw.exe'" -ErrorAction SilentlyContinue
        foreach ($p in $procs) {
            if ([string]$p.CommandLine -match '-m\s+jarvis_desktop') {
                return $true
            }
        }
    } catch {
        return $false
    }
    return $false
}

function Wait-HttpReady {
    param(
        [string]$Label,
        [string]$Url,
        [int]$TimeoutSeconds = 45,
        [switch]$ExpectReadyJson
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $lastErr = ""
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -Method Get -TimeoutSec 3 -UseBasicParsing -ErrorAction Stop
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 300) {
                if (-not $ExpectReadyJson) {
                    Write-Host "[STACK] $Label listo ($Url -> HTTP $($resp.StatusCode))"
                    return
                }
                $parsed = $resp.Content | ConvertFrom-Json
                if ($parsed.status -eq "ready" -or $parsed.status -eq "ok") {
                    Write-Host "[STACK] $Label listo ($Url -> $($parsed.status))"
                    return
                }
                $lastErr = "status=$($parsed.status)"
            } else {
                $lastErr = "HTTP $($resp.StatusCode)"
            }
        } catch {
            $lastErr = $_.Exception.Message
        }
        Start-Sleep -Milliseconds 600
    }
    throw "Timeout esperando $Label en $Url ($lastErr)."
}

$loadedEnvCount = Import-DotEnvSafe -Path $EnvFile

$PythonExe = Resolve-PythonExe
$NodeExe = Resolve-NodeExe
$OllamaExe = Resolve-OllamaExe

$LocalBridgeNodeModules = Join-Path $BridgeDir "node_modules"
$BridgeNodePath = $null
$BridgeInstallNeeded = $false
if (Test-Path $LocalBridgeNodeModules) {
    $BridgeResolution = "local ($LocalBridgeNodeModules)"
} elseif (Test-Path $FallbackBridgeNodeModules) {
    $BridgeNodePath = $FallbackBridgeNodeModules
    $BridgeResolution = "NODE_PATH ($FallbackBridgeNodeModules)"
} else {
    $BridgeInstallNeeded = $true
    $BridgeResolution = "npm install required in $BridgeDir"
}

$NextCli = Join-Path $FrontendDir "node_modules\next\dist\bin\next"
$FrontendSrcDir = Join-Path $FrontendDir "src"
$FrontendBuildNeeded = $RebuildFrontend -or (-not (Test-Path $StandaloneServer))
if (-not $FrontendBuildNeeded -and (Test-Path $StandaloneServer) -and (Test-Path $FrontendSrcDir)) {
    $standaloneTime = (Get-Item $StandaloneServer).LastWriteTimeUtc
    $newerSrc = Get-ChildItem -Path $FrontendSrcDir -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTimeUtc -gt $standaloneTime } |
        Select-Object -First 1
    if ($newerSrc) {
        $FrontendBuildNeeded = $true
    }
}
$OllamaReachable = Test-TcpPort -HostName "127.0.0.1" -Port 11434

$CodigoPath = Join-Path $RepoRoot "codigo"
$DesktopPath = Join-Path $RepoRoot "desktop"
$ExistingPyPath = [Environment]::GetEnvironmentVariable("PYTHONPATH", "Process")
$EffectivePyPath = if ([string]::IsNullOrWhiteSpace($ExistingPyPath)) {
    $CodigoPath
} else {
    "$CodigoPath;$ExistingPyPath"
}

$ClapScript = Join-Path $RepoRoot "scripts\clap_sentinel.py"
$BridgeServer = Join-Path $BridgeDir "server.js"
$UiUrl = "http://127.0.0.1:$UiPort"
$ApiReadyUrl = "http://127.0.0.1:$ApiPort/readyz"
$HudUrl = "http://127.0.0.1:$UiPort/?mode=hud&autolisten=1"

if ($DryRun) {
    Write-Host "=== JARVIS Stack Launcher (DryRun) ==="
    Write-Host "RepoRoot           : $RepoRoot"
    Write-Host ".env loaded vars   : $loadedEnvCount (file exists: $(Test-Path $EnvFile))"
    Write-Host "DataDir            : $DataDir (exists: $(Test-Path $DataDir))"
    Write-Host "LogsDir            : $LogsDir (exists: $(Test-Path $LogsDir))"
    Write-Host "PythonExe          : $PythonExe"
    Write-Host "NodeExe            : $NodeExe"
    Write-Host "OllamaExe          : $(if ($OllamaExe) { $OllamaExe } else { '<not found>' }) (127.0.0.1:11434 reachable: $OllamaReachable)"
    Write-Host "WA Bridge Modules  : $BridgeResolution"
    Write-Host "Frontend Standalone: $StandaloneServer (build needed: $FrontendBuildNeeded)"
    Write-Host "Desktop Tray Agent : enabled=$([bool](-not $NoDesktopAgent)) (already running: $(Test-DesktopAgentRunning))"
    Write-Host "Commands:"
    if (-not $OllamaReachable -and $OllamaExe) {
        Write-Host "  [ollama]          $OllamaExe serve"
    }
    if ($BridgeInstallNeeded) {
        Write-Host "  [wa-deps]         npm install --no-audit --no-fund (cwd: $BridgeDir)"
    }
    if ($FrontendBuildNeeded) {
        Write-Host "  [frontend-build]  `"$NodeExe`" `"$NextCli`" build (cwd: $FrontendDir) + sync .next/static & public -> standalone"
    }
    Write-Host "  [jarvis-api]      `"$PythonExe`" -m jarvis serve --host 127.0.0.1 --port $ApiPort (PYTHONUNBUFFERED=1)"
    Write-Host "  [jarvis-ui]       `"$NodeExe`" `"$StandaloneServer`" (PORT=$UiPort HOSTNAME=127.0.0.1)"
    Write-Host "  [whatsapp-bridge] `"$NodeExe`" `"$BridgeServer`" (WA_BRIDGE_PORT=$BridgePort$(if ($BridgeNodePath) { ", NODE_PATH=$BridgeNodePath" }))"
    if (-not $NoDesktopAgent) {
        Write-Host "  [jarvis-desktop]  `"$PythonExe`" -m jarvis_desktop --gateway-url http://127.0.0.1:$ApiPort --pwa-url `"$UiUrl`""
    }
    if ($WithClapSentinel) {
        Write-Host "  [clap-sentinel]   `"$PythonExe`" `"$ClapScript`" --api-url http://127.0.0.1:$ApiPort --ui-url `"$HudUrl`""
    }
    Write-Host "  [health-checks]   GET $ApiReadyUrl ; GET $UiUrl"
    if (-not $NoBrowser) {
        Write-Host "  [browser]         $UiUrl"
    }
    exit 0
}

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

Stop-ExistingJarvisProcesses -RepoRootPath $RepoRoot -ManifestPath $PidsFile -StopDesktopAgent:(-not $NoDesktopAgent)

$TrackedProcesses = New-Object System.Collections.ArrayList

if (-not $OllamaReachable) {
    if ($OllamaExe) {
        Write-Host "[STACK] Iniciando Ollama en segundo plano..."
        $ollamaProc = Start-TrackedProcess `
            -Name "ollama" `
            -FilePath $OllamaExe `
            -ArgumentList @("serve") `
            -WorkingDirectory $RepoRoot `
            -LogsPath $LogsDir
        [void]$TrackedProcesses.Add($ollamaProc)
        Start-Sleep -Seconds 2
    } else {
        Write-Warning "[STACK] Ollama no responde en 127.0.0.1:11434 y no se encontró ollama.exe."
    }
}

if ($BridgeInstallNeeded) {
    Write-Host "[STACK] Instalando dependencias de WhatsApp Bridge..."
    $npmCli = Join-Path (Split-Path -Parent $NodeExe) "node_modules\npm\bin\npm-cli.js"
    Push-Location $BridgeDir
    try {
        if (Test-Path $npmCli) {
            & $NodeExe $npmCli install --no-audit --no-fund
        } else {
            & npm install --no-audit --no-fund
        }
        if ($LASTEXITCODE -ne 0) {
            throw "Falló npm install en $BridgeDir (exit $LASTEXITCODE)."
        }
    } finally {
        Pop-Location
    }
}

if ($FrontendBuildNeeded) {
    Write-Host "[STACK] Compilando frontend Next.js standalone..."
    $prevTelemetry = [Environment]::GetEnvironmentVariable("NEXT_TELEMETRY_DISABLED", "Process")
    $prevPath = [Environment]::GetEnvironmentVariable("PATH", "Process")
    $NodeDir = Split-Path -Parent $NodeExe
    [Environment]::SetEnvironmentVariable("NEXT_TELEMETRY_DISABLED", "1", "Process")
    [Environment]::SetEnvironmentVariable("PATH", "$NodeDir;$prevPath", "Process")
    Push-Location $FrontendDir
    try {
        & $NodeExe $NextCli build
        if ($LASTEXITCODE -ne 0) {
            throw "Falló next build (exit $LASTEXITCODE)."
        }
    } finally {
        Pop-Location
        [Environment]::SetEnvironmentVariable("NEXT_TELEMETRY_DISABLED", $prevTelemetry, "Process")
        [Environment]::SetEnvironmentVariable("PATH", $prevPath, "Process")
    }
}

$StaticSrc = Join-Path $FrontendDir ".next\static"
$StaticDst = Join-Path $StandaloneDir ".next\static"
if ((Test-Path $StaticSrc) -and ($FrontendBuildNeeded -or (-not (Test-Path $StaticDst)))) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $StaticDst) | Out-Null
    if (Test-Path $StaticDst) {
        Remove-Item -Path $StaticDst -Recurse -Force -ErrorAction SilentlyContinue
    }
    Copy-Item -Path $StaticSrc -Destination $StaticDst -Recurse -Force
}
$PublicSrc = Join-Path $FrontendDir "public"
$PublicDst = Join-Path $StandaloneDir "public"
if ((Test-Path $PublicSrc) -and ($FrontendBuildNeeded -or (-not (Test-Path $PublicDst)))) {
    if (Test-Path $PublicDst) {
        Remove-Item -Path $PublicDst -Recurse -Force -ErrorAction SilentlyContinue
    }
    Copy-Item -Path $PublicSrc -Destination $PublicDst -Recurse -Force
}

Write-Host "[STACK] Lanzando jarvis-api en http://127.0.0.1:$ApiPort ..."
$apiProc = Start-TrackedProcess `
    -Name "jarvis-api" `
    -FilePath $PythonExe `
    -ArgumentList @("-m", "jarvis", "serve", "--host", "127.0.0.1", "--port", "$ApiPort") `
    -WorkingDirectory $RepoRoot `
    -EnvOverrides @{
        PYTHONPATH = $EffectivePyPath
        PYTHONDONTWRITEBYTECODE = "1"
        PYTHONUNBUFFERED = "1"
        JARVIS_WA_BRIDGE_URL = "http://127.0.0.1:$BridgePort"
        JARVIS_AUTO_RECOVER_ON_BOOT = "false"
    } `
    -LogsPath $LogsDir
[void]$TrackedProcesses.Add($apiProc)

Write-Host "[STACK] Lanzando Next.js standalone en http://127.0.0.1:$UiPort ..."
$uiProc = Start-TrackedProcess `
    -Name "jarvis-ui" `
    -FilePath $NodeExe `
    -ArgumentList @($StandaloneServer) `
    -WorkingDirectory $StandaloneDir `
    -EnvOverrides @{
        PORT = "$UiPort"
        HOSTNAME = "127.0.0.1"
        NEXT_TELEMETRY_DISABLED = "1"
    } `
    -LogsPath $LogsDir
[void]$TrackedProcesses.Add($uiProc)

Write-Host "[STACK] Lanzando WhatsApp Bridge en http://127.0.0.1:$BridgePort ..."
$bridgeEnv = @{
    WA_BRIDGE_HOST = "127.0.0.1"
    WA_BRIDGE_PORT = "$BridgePort"
    JARVIS_WEBHOOK_URL = "http://127.0.0.1:$ApiPort/api/v1/channels/whatsapp/webhook"
}
if ($BridgeNodePath) {
    $bridgeEnv["NODE_PATH"] = $BridgeNodePath
}
$bridgeProc = Start-TrackedProcess `
    -Name "whatsapp-bridge" `
    -FilePath $NodeExe `
    -ArgumentList @($BridgeServer) `
    -WorkingDirectory $BridgeDir `
    -EnvOverrides $bridgeEnv `
    -LogsPath $LogsDir
[void]$TrackedProcesses.Add($bridgeProc)

if ($WithClapSentinel) {
    Write-Host "[STACK] Lanzando Clap Sentinel (doble aplauso)..."
    $clapProc = Start-TrackedProcess `
        -Name "clap-sentinel" `
        -FilePath $PythonExe `
        -ArgumentList @($ClapScript, "--api-url", "http://127.0.0.1:$ApiPort", "--ui-url", $HudUrl) `
        -WorkingDirectory $RepoRoot `
        -EnvOverrides @{
            PYTHONDONTWRITEBYTECODE = "1"
            PYTHONUNBUFFERED = "1"
        } `
        -LogsPath $LogsDir
    [void]$TrackedProcesses.Add($clapProc)
}

Write-Host "[STACK] Esperando health-checks de API y UI..."
try {
    Wait-HttpReady -Label "jarvis-api" -Url $ApiReadyUrl -TimeoutSeconds 45 -ExpectReadyJson
    Wait-HttpReady -Label "jarvis-ui" -Url $UiUrl -TimeoutSeconds 30
} catch {
    $apiErrLog = Join-Path $LogsDir "jarvis-api.err.log"
    $uiErrLog = Join-Path $LogsDir "jarvis-ui.err.log"
    if (Test-Path $apiErrLog) {
        Write-Warning "--- Últimas líneas de jarvis-api.err.log ---"
        Get-Content $apiErrLog -Tail 20 | ForEach-Object { Write-Warning $_ }
    }
    if (Test-Path $uiErrLog) {
        Write-Warning "--- Últimas líneas de jarvis-ui.err.log ---"
        Get-Content $uiErrLog -Tail 20 | ForEach-Object { Write-Warning $_ }
    }
    throw
}

if (-not $NoDesktopAgent) {
    if (-not (Test-DesktopAgentRunning)) {
        Write-Host "[STACK] Lanzando agente de bandeja Windows (jarvis-desktop)..."
        $desktopArgs = @("-m", "jarvis_desktop", "--gateway-url", "http://127.0.0.1:$ApiPort", "--pwa-url", $UiUrl)
        if (-not $WithClapSentinel) {
            $desktopArgs += "--disable-clap"
        }
        $desktopProc = Start-TrackedProcess `
            -Name "jarvis-desktop" `
            -FilePath $PythonExe `
            -ArgumentList $desktopArgs `
            -WorkingDirectory $RepoRoot `
            -EnvOverrides @{
                PYTHONPATH = $DesktopPath
                PYTHONDONTWRITEBYTECODE = "1"
                PYTHONUNBUFFERED = "1"
            } `
            -LogsPath $LogsDir
        [void]$TrackedProcesses.Add($desktopProc)
    } else {
        Write-Host "[STACK] jarvis-desktop ya se encontraba activo (instancia única respetada)."
    }
}

$manifest = [pscustomobject]@{
    started_at = (Get-Date).ToString("o")
    repo_root = $RepoRoot
    api_port = $ApiPort
    ui_port = $UiPort
    bridge_port = $BridgePort
    processes = @($TrackedProcesses)
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content -Path $PidsFile -Encoding UTF8

Write-Host "[STACK] PIDs guardados en $PidsFile"
if (-not $NoBrowser) {
    Write-Host "[STACK] Abriendo consola JARVIS en $UiUrl"
    Start-Process $UiUrl | Out-Null
} else {
    Write-Host "[STACK] Stack JARVIS operativo en $UiUrl (API: http://127.0.0.1:$ApiPort)"
}
