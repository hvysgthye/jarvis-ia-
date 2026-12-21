<#
.SYNOPSIS
    Local operational launcher for JARVIS Modular v0.13.0+ (127.0.0.1 loopback-only).

.DESCRIPTION
    Manages the 3 local JARVIS Modular services bound strictly to 127.0.0.1:
      1. Ollama          (127.0.0.1:11434) - Health: GET /api/tags
      2. FastAPI Gateway (127.0.0.1:8000)  - Health: GET /v1/intelligence/health
      3. Next.js Cockpit (127.0.0.1:3000)  - Health: GET /

    Compatible with Windows PowerShell 5.1.
    Stores runtime logs under $env:TEMP\jarvis_logs and PID manifest under
    $env:TEMP\jarvis_local_pids.json so zero runtime files are written into the repo.
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Stop,
    [string]$WorkspaceId = "default_workspace",
    [int]$HealthTimeoutSeconds = 30
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ($HealthTimeoutSeconds -lt 1) {
    throw "HealthTimeoutSeconds must be >= 1 (received: $HealthTimeoutSeconds)."
}

if ([string]::IsNullOrWhiteSpace($WorkspaceId)) {
    throw "WorkspaceId cannot be empty."
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
$CodigoDir = Join-Path $RepoRoot "codigo"
$FrontendDir = Join-Path $RepoRoot "frontend"
$NextCmdBin = Join-Path $FrontendDir "node_modules\.bin\next.cmd"
$NextDistBin = Join-Path $FrontendDir "node_modules\next\dist\bin\next"
$NextBuildDir = Join-Path $FrontendDir ".next"
$StandaloneDir = Join-Path $NextBuildDir "standalone"
$StandaloneServer = Join-Path $StandaloneDir "server.js"

$LiveDataDir = Join-Path $RepoRoot "data"
$LogsDir = Join-Path $RepoRoot "logs"
$PidsFile = Join-Path $env:TEMP "jarvis_local_pids.json"

$LoopbackHost = "127.0.0.1"
$OllamaPort = 11434
$GatewayPort = 8000
$CockpitPort = 3000

$OllamaHealthUrl = "http://${LoopbackHost}:${OllamaPort}/api/tags"
$GatewayHealthUrl = "http://${LoopbackHost}:${GatewayPort}/v1/intelligence/health"
$CockpitHealthUrl = "http://${LoopbackHost}:${CockpitPort}"

function Test-TcpPort {
    param(
        [string]$HostName = "127.0.0.1",
        [int]$Port,
        [int]$TimeoutMs = 700
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($HostName, $Port, $null, $null)
        $connected = $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if ($connected -and $client.Connected) {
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

function Test-HttpEndpoint {
    param(
        [string]$Url,
        [int]$TimeoutSec = 3
    )
    try {
        $resp = Invoke-WebRequest -Uri $Url -Method Get -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        $code = [int]$resp.StatusCode
        return ($code -ge 200 -and $code -lt 400)
    } catch {
        return $false
    }
}

function Wait-HttpHealth {
    param(
        [string]$ServiceName,
        [string]$Url,
        [int]$TimeoutSeconds
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-HttpEndpoint -Url $Url -TimeoutSec 3) {
            return $true
        }
        Start-Sleep -Milliseconds 500
    }
    return (Test-HttpEndpoint -Url $Url -TimeoutSec 3)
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
    return $null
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
    return $null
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

function Format-ProcessArg {
    param([string]$Value)
    if ($Value -match '[\s"]') {
        $escaped = $Value -replace '"', '\"'
        return '"' + $escaped + '"'
    }
    return $Value
}

function Start-ManagedService {
    param(
        [string]$Name,
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$WorkingDirectory,
        [hashtable]$EnvOverrides,
        [string]$LogsPath,
        [int]$Port,
        [string]$HealthUrl
    )
    $outLog = Join-Path $LogsPath "$Name.out.log"
    $errLog = Join-Path $LogsPath "$Name.err.log"

    $quotedArgs = @()
    foreach ($arg in $ArgumentList) {
        $quotedArgs += (Format-ProcessArg -Value $arg)
    }

    $saved = @{}
    foreach ($k in $EnvOverrides.Keys) {
        if (Test-Path "Env:$k") {
            $saved[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
        } else {
            $saved[$k] = $null
        }
        [Environment]::SetEnvironmentVariable($k, [string]$EnvOverrides[$k], "Process")
    }

    try {
        $proc = Start-Process `
            -FilePath $FilePath `
            -ArgumentList $quotedArgs `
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
        name        = $Name
        pid         = $proc.Id
        port        = $Port
        health_url  = $HealthUrl
        started_at  = (Get-Date).ToString("o")
        executable  = $FilePath
        args        = ($quotedArgs -join " ")
        working_dir = $WorkingDirectory
        stdout_log  = $outLog
        stderr_log  = $errLog
    }
}

function Get-ProcessCommandLineSafe {
    param([int]$ProcessId)
    try {
        $cim = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
        if ($null -ne $cim -and $null -ne $cim.CommandLine) {
            return [string]$cim.CommandLine
        }
    } catch {
        # Fallback silently if CIM is unavailable
    }
    return ""
}

function Test-ProcessMatchesService {
    param(
        [string]$ServiceHint,
        [System.Diagnostics.Process]$ProcessObj,
        [string]$CommandLine
    )
    $pname = $ProcessObj.ProcessName.ToLowerInvariant()
    $cmd = ($CommandLine + "").ToLowerInvariant()
    switch ($ServiceHint) {
        "ollama" {
            return ($pname -like "ollama*")
        }
        "fastapi-gateway" {
            return (($pname -like "python*") -and ($cmd -like "*uvicorn*" -or $cmd -like "*jarvis.gateway.api*" -or $cmd -like "*jarvis*"))
        }
        "nextjs-cockpit" {
            return (($pname -eq "node") -and ($cmd -like "*next*" -or $cmd -like "*frontend*" -or $cmd -like "*server.js*"))
        }
        default {
            return ($pname -like "ollama*" -or $pname -like "python*" -or $pname -eq "node")
        }
    }
}

function Get-ListeningPidsOnPort {
    param([int]$Port)
    $pids = New-Object System.Collections.ArrayList
    try {
        $conns = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
        foreach ($c in $conns) {
            $ownerPid = [int]$c.OwningProcess
            if ($ownerPid -gt 0 -and (-not $pids.Contains($ownerPid))) {
                [void]$pids.Add($ownerPid)
            }
        }
    } catch {
        # Fallback to netstat if NetTCPIP module is unavailable
        $lines = @(netstat -ano -p TCP 2>$null)
        foreach ($line in $lines) {
            if ($line -match "^\s*TCP\s+\S+:${Port}\s+\S+\s+LISTENING\s+(\d+)\s*$") {
                $ownerPid = [int]$matches[1]
                if ($ownerPid -gt 0 -and (-not $pids.Contains($ownerPid))) {
                    [void]$pids.Add($ownerPid)
                }
            }
        }
    }
    return @($pids)
}

function Stop-JarvisLocalStack {
    param([switch]$IsDryRun)

    Write-Host "=== JARVIS Modular Local Stack - Stop ==="
    Write-Host "PID manifest : $PidsFile (exists: $(Test-Path $PidsFile))"

    $stoppedPids = New-Object System.Collections.ArrayList

    if (Test-Path $PidsFile) {
        try {
            $raw = Get-Content -Path $PidsFile -Raw -Encoding UTF8
            $manifest = $raw | ConvertFrom-Json
            if ($null -ne $manifest -and ($manifest.PSObject.Properties.Match("processes").Count -gt 0)) {
                $entries = @($manifest.processes)
                foreach ($entry in $entries) {
                    $svcName = [string]$entry.name
                    $targetPid = [int]$entry.pid
                    if ($targetPid -le 0 -or $stoppedPids.Contains($targetPid)) {
                        continue
                    }
                    $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
                    if ($null -eq $proc) {
                        Write-Host "  [SKIP] $svcName (PID $targetPid already stopped)"
                        continue
                    }
                    $cmdLine = Get-ProcessCommandLineSafe -ProcessId $targetPid
                    if (-not (Test-ProcessMatchesService -ServiceHint $svcName -ProcessObj $proc -CommandLine $cmdLine)) {
                        Write-Warning "  [GUARD] PID $targetPid ($($proc.ProcessName)) does not match expected service '$svcName'; skipped."
                        continue
                    }
                    if ($IsDryRun) {
                        Write-Host "  [DRY-RUN] Would stop registered $svcName (PID $targetPid, proc=$($proc.ProcessName))"
                    } else {
                        Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
                        Write-Host "  [STOPPED] $svcName (PID $targetPid, proc=$($proc.ProcessName))"
                    }
                    [void]$stoppedPids.Add($targetPid)
                }
            }
        } catch {
            Write-Warning "Could not parse $PidsFile cleanly: $($_.Exception.Message)"
        }

        if (-not $IsDryRun) {
            Remove-Item -Path $PidsFile -Force -ErrorAction SilentlyContinue
            Write-Host "Removed PID manifest: $PidsFile"
        }
    }

    $portMap = @(
        [pscustomobject]@{ Name = "nextjs-cockpit";  Port = $CockpitPort },
        [pscustomobject]@{ Name = "fastapi-gateway"; Port = $GatewayPort },
        [pscustomobject]@{ Name = "ollama";          Port = $OllamaPort }
    )

    foreach ($item in $portMap) {
        $listeningPids = @(Get-ListeningPidsOnPort -Port $item.Port)
        foreach ($lpid in $listeningPids) {
            if ($stoppedPids.Contains($lpid)) {
                continue
            }
            $proc = Get-Process -Id $lpid -ErrorAction SilentlyContinue
            if ($null -eq $proc) {
                continue
            }
            $cmdLine = Get-ProcessCommandLineSafe -ProcessId $lpid
            if (Test-ProcessMatchesService -ServiceHint $item.Name -ProcessObj $proc -CommandLine $cmdLine) {
                if ($IsDryRun) {
                    Write-Host "  [DRY-RUN] Would stop port $($item.Port) listener for $($item.Name) (PID $lpid, proc=$($proc.ProcessName))"
                } else {
                    Stop-Process -Id $lpid -Force -ErrorAction SilentlyContinue
                    Write-Host "  [STOPPED] Port $($item.Port) listener for $($item.Name) (PID $lpid, proc=$($proc.ProcessName))"
                }
                [void]$stoppedPids.Add($lpid)
            } else {
                Write-Warning "  [GUARD] Port $($item.Port) is held by PID $lpid ($($proc.ProcessName)), not confirmed as $($item.Name); left running."
            }
        }
    }

    if ($stoppedPids.Count -eq 0) {
        Write-Host "No active JARVIS local services found to stop."
    }
    return
}

if ($Stop) {
    Stop-JarvisLocalStack -IsDryRun:$DryRun
    exit 0
}

# Resolve binaries and paths
$PythonExe = Resolve-PythonExe
$NodeExe = Resolve-NodeExe
$OllamaExe = Resolve-OllamaExe

$NextCmdExists = Test-Path $NextCmdBin
$NextDistExists = Test-Path $NextDistBin
$NextBuildExists = Test-Path $NextBuildDir
$StandaloneExists = Test-Path $StandaloneServer
$CodigoExists = Test-Path $CodigoDir

$ExistingPyPath = [Environment]::GetEnvironmentVariable("PYTHONPATH", "Process")
$EffectivePyPath = if ([string]::IsNullOrWhiteSpace($ExistingPyPath)) {
    $CodigoDir
} else {
    "$CodigoDir;$ExistingPyPath"
}

$OllamaListening = Test-TcpPort -HostName $LoopbackHost -Port $OllamaPort
$GatewayListening = Test-TcpPort -HostName $LoopbackHost -Port $GatewayPort
$CockpitListening = Test-TcpPort -HostName $LoopbackHost -Port $CockpitPort

$OllamaEnv = @{
    OLLAMA_HOST              = "${LoopbackHost}:${OllamaPort}"
    OLLAMA_MAX_LOADED_MODELS = "1"
    OLLAMA_KEEP_ALIVE        = "30s"
}

$GatewayEnv = @{
    PYTHONPATH               = $EffectivePyPath
    PYTHONDONTWRITEBYTECODE  = "1"
    JARVIS_WORKSPACE_ID      = $WorkspaceId
    JARVIS_PERSONAL_LOCAL_MODE = "true"
    JARVIS_LLM_PROVIDER      = "router"
    JARVIS_PRIMARY_PROVIDER  = "gemini"
    JARVIS_LLM_FALLBACK_PROVIDER = "ollama"
    JARVIS_GEMINI_MODEL      = "gemini-2.5-flash"
    OLLAMA_HOST              = "${LoopbackHost}:${OllamaPort}"
    OLLAMA_BASE_URL          = "http://${LoopbackHost}:${OllamaPort}"
    JARVIS_OLLAMA_MODEL      = "qwen3.5:9b"
    OLLAMA_MODEL             = "qwen3.5:9b"
    JARVIS_DATA_DIR          = $LiveDataDir
    JARVIS_DB_PATH           = (Join-Path $LiveDataDir "jarvis_events.db")
    JARVIS_VECTOR_DB_PATH    = (Join-Path $LiveDataDir "jarvis_vectors.db")
    JARVIS_TELEMETRY_DB_PATH = (Join-Path $LiveDataDir "jarvis_telemetry.db")
    JARVIS_RAG_DB_PATH       = (Join-Path $LiveDataDir "rag_local.db")
    JARVIS_AUTONOMY_DB_PATH  = (Join-Path $LiveDataDir "autonomy.db")
    JARVIS_SYNC_OUTBOX_DB_PATH = (Join-Path $LiveDataDir "sync_outbox.db")
    JARVIS_APPROVALS_DB_PATH = (Join-Path $LiveDataDir "jarvis_approvals.db")
}

# Respeta JARVIS_AUTH_ENABLED de .env (por defecto fail-closed = true en SystemConfiguration).
# Solo se propaga si el operador lo definió explícitamente en el entorno actual; jamás se fuerza "false".
$EffectiveAuthDisplay = "<from .env / default true>"
if (Test-Path "Env:JARVIS_AUTH_ENABLED") {
    $explicitAuth = [Environment]::GetEnvironmentVariable("JARVIS_AUTH_ENABLED", "Process")
    if (-not [string]::IsNullOrWhiteSpace($explicitAuth)) {
        $GatewayEnv["JARVIS_AUTH_ENABLED"] = $explicitAuth.Trim()
        $EffectiveAuthDisplay = $explicitAuth.Trim()
    }
}

$CockpitEnv = @{
    NEXT_TELEMETRY_DISABLED    = "1"
    NEXT_PUBLIC_JARVIS_API_URL = "http://${LoopbackHost}:${GatewayPort}"
    NEXT_PUBLIC_API_URL        = "http://${LoopbackHost}:${GatewayPort}"
    JARVIS_WORKSPACE_ID        = $WorkspaceId
    PORT                       = "$CockpitPort"
    HOSTNAME                   = $LoopbackHost
}

$OllamaArgs = @("serve")
$GatewayArgs = @("-m", "uvicorn", "jarvis.runtime:create_runtime_api_app", "--factory", "--host", $LoopbackHost, "--port", "$GatewayPort")
$CockpitWorkDir = if ($StandaloneExists) { $StandaloneDir } else { $FrontendDir }
$CockpitArgs = if ($StandaloneExists) {
    @("server.js")
} else {
    @($NextDistBin, "start", "-H", $LoopbackHost, "-p", "$CockpitPort")
}

if ($DryRun) {
    Write-Host "=== JARVIS Modular Local Launcher (DryRun) ==="
    Write-Host "RepoRoot             : $RepoRoot"
    Write-Host "WorkspaceId          : $WorkspaceId"
    Write-Host "HealthTimeoutSeconds : $HealthTimeoutSeconds"
    Write-Host "LogsDir              : $LogsDir (exists: $(Test-Path $LogsDir))"
    Write-Host "PidsFile             : $PidsFile (exists: $(Test-Path $PidsFile))"
    Write-Host ""
    Write-Host "--- Binary & Path Checks ---"
    Write-Host "OllamaExe            : $(if ($OllamaExe) { $OllamaExe } else { '<NOT FOUND>' })"
    Write-Host "PythonExe            : $(if ($PythonExe) { $PythonExe } else { '<NOT FOUND>' })"
    Write-Host "CodigoDir            : $CodigoDir (exists: $CodigoExists)"
    Write-Host "NodeExe              : $(if ($NodeExe) { $NodeExe } else { '<NOT FOUND>' })"
    Write-Host "NextCmdBin           : $NextCmdBin (exists: $NextCmdExists)"
    Write-Host "NextDistBin          : $NextDistBin (exists: $NextDistExists)"
    Write-Host "Frontend .next build : $NextBuildDir (exists: $NextBuildExists)"
    Write-Host ""
    Write-Host "--- Loopback Port Probe (127.0.0.1) ---"
    Write-Host "127.0.0.1:$OllamaPort  (ollama)          : $(if ($OllamaListening) { 'LISTENING (would skip launch)' } else { 'FREE (would start)' })"
    Write-Host "127.0.0.1:$GatewayPort   (fastapi-gateway) : $(if ($GatewayListening) { 'LISTENING (would skip launch)' } else { 'FREE (would start)' })"
    Write-Host "127.0.0.1:$CockpitPort   (nextjs-cockpit)  : $(if ($CockpitListening) { 'LISTENING (would skip launch)' } else { 'FREE (would start)' })"
    Write-Host ""
    Write-Host "--- Planned Startup Sequence ---"
    Write-Host "[1/3] ollama"
    Write-Host "  Command     : `"$OllamaExe`" serve"
    Write-Host "  WorkDir     : $RepoRoot"
    Write-Host "  Env         : OLLAMA_HOST=$($OllamaEnv['OLLAMA_HOST']); OLLAMA_MAX_LOADED_MODELS=$($OllamaEnv['OLLAMA_MAX_LOADED_MODELS']); OLLAMA_KEEP_ALIVE=$($OllamaEnv['OLLAMA_KEEP_ALIVE'])"
    Write-Host "  Healthcheck : GET $OllamaHealthUrl (timeout=${HealthTimeoutSeconds}s)"
    Write-Host ""
    Write-Host "[2/3] fastapi-gateway"
    Write-Host "  Command     : `"$PythonExe`" -m uvicorn jarvis.runtime:create_runtime_api_app --factory --host $LoopbackHost --port $GatewayPort"
    Write-Host "  WorkDir     : $RepoRoot"
    Write-Host "  Env         : PYTHONPATH=codigo ($EffectivePyPath); PYTHONDONTWRITEBYTECODE=1; JARVIS_WORKSPACE_ID=$WorkspaceId; JARVIS_AUTH_ENABLED=$EffectiveAuthDisplay; JARVIS_LLM_PROVIDER=$($GatewayEnv['JARVIS_LLM_PROVIDER']); JARVIS_OLLAMA_MODEL=$($GatewayEnv['JARVIS_OLLAMA_MODEL']); OLLAMA_BASE_URL=$($GatewayEnv['OLLAMA_BASE_URL'])"
    Write-Host "  Healthcheck : GET $GatewayHealthUrl (timeout=${HealthTimeoutSeconds}s)"
    Write-Host ""
    $CockpitCmdPreview = if ($StandaloneExists) {
        "`"$NodeExe`" `"$StandaloneServer`""
    } else {
        "`"$NodeExe`" `"$NextDistBin`" start -H $LoopbackHost -p $CockpitPort"
    }
    Write-Host "[3/3] nextjs-cockpit"
    Write-Host "  Command     : $CockpitCmdPreview"
    Write-Host "  WorkDir     : $CockpitWorkDir"
    Write-Host "  Env         : PORT=$CockpitPort; HOSTNAME=$LoopbackHost; NEXT_TELEMETRY_DISABLED=1; NEXT_PUBLIC_API_URL=$($CockpitEnv['NEXT_PUBLIC_API_URL']); JARVIS_WORKSPACE_ID=$WorkspaceId"
    Write-Host "  Healthcheck : GET $CockpitHealthUrl (timeout=${HealthTimeoutSeconds}s)"
    Write-Host ""
    Write-Host "DryRun completed: 0 processes started, 0 processes stopped, 0 repo files modified."
    exit 0
}

# Pre-flight validation for real startup
if (-not $CodigoExists) {
    throw "Required source directory not found: $CodigoDir"
}
if (-not $PythonExe) {
    throw "Python executable not found in .venv or PATH."
}
if (-not $NodeExe) {
    throw "node.exe not found in C:\Program Files\nodejs or PATH."
}
if (-not $NextDistExists) {
    throw "Next.js CLI entry not found at: $NextDistBin (next.cmd exists: $NextCmdExists)."
}
if (-not $NextBuildExists) {
    throw "Next.js production build directory (.next) not found at: $NextBuildDir. Run 'npm run build' in frontend first."
}

New-Item -ItemType Directory -Force -Path $LogsDir, $LiveDataDir | Out-Null

$TrackedProcesses = New-Object System.Collections.ArrayList

# 1. Start Ollama if not already listening
if ($OllamaListening) {
    Write-Host "[LOCAL] Ollama already listening on ${LoopbackHost}:${OllamaPort}; skipping launch."
} else {
    if (-not $OllamaExe) {
        throw "Ollama is not running on ${LoopbackHost}:${OllamaPort} and ollama.exe was not found."
    }
    Write-Host "[LOCAL] Starting Ollama on ${LoopbackHost}:${OllamaPort}..."
    $ollamaProc = Start-ManagedService `
        -Name "ollama" `
        -FilePath $OllamaExe `
        -ArgumentList $OllamaArgs `
        -WorkingDirectory $RepoRoot `
        -EnvOverrides $OllamaEnv `
        -LogsPath $LogsDir `
        -Port $OllamaPort `
        -HealthUrl $OllamaHealthUrl
    [void]$TrackedProcesses.Add($ollamaProc)
}

# 2. Start FastAPI Gateway if not already listening
if ($GatewayListening) {
    Write-Host "[LOCAL] FastAPI Gateway already listening on ${LoopbackHost}:${GatewayPort}; skipping launch."
} else {
    Write-Host "[LOCAL] Starting FastAPI Gateway on ${LoopbackHost}:${GatewayPort}..."
    $gwProc = Start-ManagedService `
        -Name "fastapi-gateway" `
        -FilePath $PythonExe `
        -ArgumentList $GatewayArgs `
        -WorkingDirectory $RepoRoot `
        -EnvOverrides $GatewayEnv `
        -LogsPath $LogsDir `
        -Port $GatewayPort `
        -HealthUrl $GatewayHealthUrl
    [void]$TrackedProcesses.Add($gwProc)
}

# 3. Start Next.js Cockpit if not already listening
if ($CockpitListening) {
    Write-Host "[LOCAL] Next.js Cockpit already listening on ${LoopbackHost}:${CockpitPort}; skipping launch."
} else {
    if ($StandaloneExists) {
        $StaticSrc = Join-Path $NextBuildDir "static"
        $StaticDst = Join-Path $StandaloneDir ".next\static"
        if (Test-Path $StaticSrc) {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $StaticDst) | Out-Null
            Copy-Item -Path $StaticSrc -Destination $StaticDst -Recurse -Force
            Write-Host "[LOCAL] Synced Next.js static assets -> $StaticDst"
        }
        $PublicSrc = Join-Path $FrontendDir "public"
        $PublicDst = Join-Path $StandaloneDir "public"
        if (Test-Path $PublicSrc) {
            Copy-Item -Path $PublicSrc -Destination $PublicDst -Recurse -Force
            Write-Host "[LOCAL] Synced Next.js public assets -> $PublicDst"
        }
    }
    Write-Host "[LOCAL] Starting Next.js Cockpit on ${LoopbackHost}:${CockpitPort}..."
    $uiProc = Start-ManagedService `
        -Name "nextjs-cockpit" `
        -FilePath $NodeExe `
        -ArgumentList $CockpitArgs `
        -WorkingDirectory $CockpitWorkDir `
        -EnvOverrides $CockpitEnv `
        -LogsPath $LogsDir `
        -Port $CockpitPort `
        -HealthUrl $CockpitHealthUrl
    [void]$TrackedProcesses.Add($uiProc)
}

# Persist PID manifest under $env:TEMP (never inside the repository)
$manifest = [pscustomobject]@{
    started_at   = (Get-Date).ToString("o")
    repo_root    = $RepoRoot
    workspace_id = $WorkspaceId
    logs_dir     = $LogsDir
    processes    = @($TrackedProcesses)
}
$manifest | ConvertTo-Json -Depth 5 | Set-Content -Path $PidsFile -Encoding UTF8
Write-Host "[LOCAL] PID manifest saved to $PidsFile"

# Bounded healthchecks across all 3 endpoints
$checks = @(
    [pscustomobject]@{ Name = "ollama";          Url = $OllamaHealthUrl },
    [pscustomobject]@{ Name = "fastapi-gateway"; Url = $GatewayHealthUrl },
    [pscustomobject]@{ Name = "nextjs-cockpit";  Url = $CockpitHealthUrl }
)

$allHealthy = $true
foreach ($chk in $checks) {
    $ok = Wait-HttpHealth -ServiceName $chk.Name -Url $chk.Url -TimeoutSeconds $HealthTimeoutSeconds
    if ($ok) {
        Write-Host "[HEALTH PASS] $($chk.Name) -> $($chk.Url)"
    } else {
        Write-Warning "[HEALTH FAIL] $($chk.Name) did not respond healthy at $($chk.Url) within ${HealthTimeoutSeconds}s (logs: $LogsDir)"
        $allHealthy = $false
    }
}

if (-not $allHealthy) {
    exit 1
}

Write-Host "[LOCAL] All 3 JARVIS local services are healthy on 127.0.0.1."
exit 0
