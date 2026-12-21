[CmdletBinding()]
param(
    [switch]$WithClapSentinel,
    [switch]$NoStartNow,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$StartScript = Join-Path $ProjectRoot "scripts\start_jarvis_stack.ps1"
if (-not (Test-Path -LiteralPath $StartScript)) {
    throw "No se encontró el script de arranque requerido: $StartScript"
}

$StartupDir = [Environment]::GetFolderPath("Startup")
if ([string]::IsNullOrWhiteSpace($StartupDir)) {
    throw "No se pudo resolver la carpeta Startup del usuario actual."
}

$TaskName = "JARVIS_IA_AutoStart"
$CurrentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$LnkPath = Join-Path $StartupDir "JARVIS_IA_AutoStart.lnk"
$LegacyVbsPath = Join-Path $StartupDir "JARVIS_AutoWake_Sentinel.vbs"

$DefaultPsExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$PowerShellExe = if (Test-Path -LiteralPath $DefaultPsExe) { $DefaultPsExe } else { "powershell.exe" }

$ArgParts = @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-WindowStyle", "Hidden",
    "-File", "`"$StartScript`""
)
if ($WithClapSentinel) {
    $ArgParts += "-WithClapSentinel"
}
$ShortcutArgs = $ArgParts -join " "

if ($DryRun) {
    Write-Host "=== JARVIS IA Windows 11 AutoStart Installer (DryRun) ==="
    Write-Host "ProjectRoot      : $ProjectRoot"
    Write-Host "TaskName         : $TaskName"
    Write-Host "TaskUser         : $CurrentUser"
    Write-Host "TaskLogonType    : Interactive"
    Write-Host "StartupDir       : $StartupDir"
    Write-Host "ShortcutPath     : $LnkPath (exists: $(Test-Path -LiteralPath $LnkPath))"
    Write-Host "LegacyVbsPresent : $(Test-Path -LiteralPath $LegacyVbsPath)"
    Write-Host "TargetPath       : $PowerShellExe"
    Write-Host "Arguments        : $ShortcutArgs"
    Write-Host "WorkingDirectory : $ProjectRoot"
    Write-Host "WithClapSentinel : $([bool]$WithClapSentinel)"
    Write-Host "StartNow         : $([bool](-not $NoStartNow))"
    Write-Host "[DRY-RUN] No se realizaron cambios en Scheduled Tasks, Startup ni procesos."
    exit 0
}

$taskRegistered = $false
try {
    $Action = New-ScheduledTaskAction -Execute $PowerShellExe -Argument $ShortcutArgs -WorkingDirectory $ProjectRoot
    $Trigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser
    $Principal = New-ScheduledTaskPrincipal -UserId $CurrentUser -LogonType Interactive -RunLevel Limited
    $Settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Hours 0)

    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $Trigger `
        -Principal $Principal `
        -Settings $Settings `
        -Description "JARVIS IA Stack AutoStart (Sesión Interactiva de Escritorio)" `
        -Force | Out-Null

    $taskRegistered = $true
    Write-Host "[AUTOSTART] Tarea programada registrada ($TaskName, LogonType=Interactive, User=$CurrentUser)"

    # Evitar doble lanzamiento si existía acceso directo previo en Startup
    foreach ($oldItem in @($LnkPath, $LegacyVbsPath)) {
        if (Test-Path -LiteralPath $oldItem) {
            Remove-Item -LiteralPath $oldItem -Force -ErrorAction SilentlyContinue
        }
    }
} catch {
    Write-Warning "[AUTOSTART] No se pudo registrar tarea programada ($_); usando acceso directo Startup como respaldo."
}

if (-not $taskRegistered) {
    if (-not (Test-Path -LiteralPath $StartupDir)) {
        New-Item -ItemType Directory -Force -Path $StartupDir | Out-Null
    }
    $WshShell = New-Object -ComObject WScript.Shell
    $Shortcut = $WshShell.CreateShortcut($LnkPath)
    $Shortcut.TargetPath = $PowerShellExe
    $Shortcut.Arguments = $ShortcutArgs
    $Shortcut.WorkingDirectory = $ProjectRoot
    $Shortcut.WindowStyle = 7
    $Shortcut.Description = "JARVIS IA Stack AutoStart"
    $Shortcut.Save()
    Write-Host "[AUTOSTART] Acceso directo creado en: $LnkPath"
}

Write-Host "[AUTOSTART] Comando: `"$PowerShellExe`" $ShortcutArgs"

if (-not $NoStartNow) {
    Write-Host "[AUTOSTART] Iniciando stack JARVIS IA ahora..."
    & $StartScript -WithClapSentinel:$WithClapSentinel
} else {
    Write-Host "[AUTOSTART] Omitiendo inicio inmediato (-NoStartNow)."
}
