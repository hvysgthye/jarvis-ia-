[CmdletBinding()]
param(
    [switch]$NoStartNow,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# -NoStartNow se acepta por simetría CLI con install_jarvis_autostart.ps1.
$null = $NoStartNow

$StartupDir = [Environment]::GetFolderPath("Startup")
if ([string]::IsNullOrWhiteSpace($StartupDir)) {
    throw "No se pudo resolver la carpeta Startup del usuario actual."
}

$LnkPath = Join-Path $StartupDir "JARVIS_IA_AutoStart.lnk"
$LegacyVbsPath = Join-Path $StartupDir "JARVIS_AutoWake_Sentinel.vbs"
$Targets = @(
    @{ Name = "Acceso directo JARVIS IA (.lnk)"; Path = $LnkPath },
    @{ Name = "Centinela legado (.vbs)"; Path = $LegacyVbsPath }
)

if ($DryRun) {
    Write-Host "=== JARVIS IA Windows 11 AutoStart Uninstaller (DryRun) ==="
    Write-Host "StartupDir : $StartupDir"
    foreach ($item in $Targets) {
        $exists = Test-Path -LiteralPath $item.Path
        $action = if ($exists) { "WOULD REMOVE" } else { "NOT PRESENT" }
        Write-Host "  [$action] $($item.Name): $($item.Path)"
    }
    Write-Host "[DRY-RUN] No se eliminó ningún archivo de Startup."
    exit 0
}

$RemovedCount = 0
foreach ($item in $Targets) {
    if (Test-Path -LiteralPath $item.Path) {
        Remove-Item -LiteralPath $item.Path -Force
        Write-Host "[AUTOSTART] Eliminado ($($item.Name)): $($item.Path)"
        $RemovedCount += 1
    } else {
        Write-Host "[AUTOSTART] No encontrado ($($item.Name)): $($item.Path)"
    }
}

Write-Host "[AUTOSTART] Desinstalación completada (archivos eliminados: $RemovedCount)."
