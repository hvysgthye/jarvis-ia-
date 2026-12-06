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

foreach ($entry in $entries) {
    $name = if ($entry.name) { [string]$entry.name } else { "process" }
    $pidVal = 0
    if ($null -ne $entry.pid -and [int]::TryParse([string]$entry.pid, [ref]$pidVal) -and $pidVal -gt 0) {
        $proc = Get-Process -Id $pidVal -ErrorAction SilentlyContinue
        if ($proc) {
            try {
                Stop-Process -Id $pidVal -Force -ErrorAction Stop
                Write-Host "[STACK] Detenido $name (PID $pidVal)."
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
