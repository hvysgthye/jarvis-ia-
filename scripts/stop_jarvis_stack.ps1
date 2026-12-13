[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogsDir = Join-Path $RepoRoot "logs"
$PidsFile = Join-Path $LogsDir "stack_pids.json"

if (-not (Test-Path $PidsFile)) {
    Write-Host "[STACK] No existe $PidsFile. No hay procesos registrados para detener."
    exit 0
}

$raw = Get-Content -Path $PidsFile -Raw -Encoding UTF8
if ([string]::IsNullOrWhiteSpace($raw)) {
    Remove-Item -Path $PidsFile -Force -ErrorAction SilentlyContinue
    Write-Host "[STACK] Archivo de PIDs vacío eliminado."
    exit 0
}

$manifest = $raw | ConvertFrom-Json
$entries = @()
if ($null -ne $manifest.processes) {
    $entries = @($manifest.processes)
}

function Get-ProcessCommandLineSafe {
    param([int]$ProcessId)
    try {
        $cim = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
        if ($null -ne $cim -and $null -ne $cim.CommandLine) {
            return [string]$cim.CommandLine
        }
    } catch {
        return ""
    }
    return ""
}

function Test-StackProcessMatch {
    param(
        [string]$ServiceName,
        [System.Diagnostics.Process]$ProcessObj,
        [string]$CommandLine
    )
    $pname = $ProcessObj.ProcessName.ToLowerInvariant()
    $cmd = ($CommandLine + "").ToLowerInvariant()
    $svc = ($ServiceName + "").ToLowerInvariant()

    # Lista blanca estricta de binarios administrados por el stack JARVIS
    $isPython = ($pname -eq "python" -or $pname -eq "pythonw" -or $pname -like "python3*")
    $isNode = ($pname -eq "node")
    $isOllama = ($pname -eq "ollama" -or $pname -like "ollama*")

    if (-not ($isPython -or $isNode -or $isOllama)) {
        return $false
    }

    switch ($svc) {
        "jarvis-api" {
            return ($isPython -and ($cmd -like "*jarvis*" -or $cmd -like "*uvicorn*"))
        }
        "fastapi-gateway" {
            return ($isPython -and ($cmd -like "*jarvis*" -or $cmd -like "*uvicorn*"))
        }
        "clap-sentinel" {
            return ($isPython -and $cmd -like "*clap_sentinel*")
        }
        "jarvis-ui" {
            return ($isNode -and ($cmd -like "*server.js*" -or $cmd -like "*next*" -or $cmd -like "*frontend*"))
        }
        "nextjs-cockpit" {
            return ($isNode -and ($cmd -like "*server.js*" -or $cmd -like "*next*" -or $cmd -like "*frontend*"))
        }
        "whatsapp-bridge" {
            return ($isNode -and ($cmd -like "*whatsapp_bridge*" -or $cmd -like "*server.js*"))
        }
        "ollama" {
            return ($isOllama -and ($cmd -eq "" -or $cmd -like "*ollama*"))
        }
        default {
            if ($isOllama) { return $true }
            if ($isPython) { return ($cmd -like "*jarvis*" -or $cmd -like "*uvicorn*" -or $cmd -like "*clap_sentinel*") }
            if ($isNode) { return ($cmd -like "*jarvis*" -or $cmd -like "*whatsapp_bridge*" -or $cmd -like "*next*" -or $cmd -like "*server.js*") }
            return $false
        }
    }
}

foreach ($entry in $entries) {
    $name = if ($entry.name) { [string]$entry.name } else { "process" }
    $pidVal = 0
    if ($null -ne $entry.pid -and [int]::TryParse([string]$entry.pid, [ref]$pidVal) -and $pidVal -gt 0) {
        $proc = Get-Process -Id $pidVal -ErrorAction SilentlyContinue
        if ($proc) {
            $cmdLine = Get-ProcessCommandLineSafe -ProcessId $pidVal
            if (-not (Test-StackProcessMatch -ServiceName $name -ProcessObj $proc -CommandLine $cmdLine)) {
                Write-Warning "[STACK][GUARD] PID $pidVal ($($proc.ProcessName)) no coincide con el servicio esperado '$name' (posible PID reciclado); omitido."
                continue
            }
            try {
                Stop-Process -Id $pidVal -Force -ErrorAction Stop
                Write-Host "[STACK] Detenido $name (PID $pidVal, proc=$($proc.ProcessName))."
            } catch {
                Write-Warning "[STACK] No se pudo detener $name (PID $pidVal): $($_.Exception.Message)"
            }
        } else {
            Write-Host "[STACK] $name (PID $pidVal) ya no estaba en ejecución."
        }
    }
}

Remove-Item -Path $PidsFile -Force -ErrorAction SilentlyContinue
Write-Host "[STACK] Limpieza completada ($PidsFile eliminado)."
