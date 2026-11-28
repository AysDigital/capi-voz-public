param(
    [string]$DesktopPath
)

$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($DesktopPath)) {
    $DesktopPath = [Environment]::GetFolderPath('Desktop')
}

$launcher = Join-Path $PSScriptRoot 'Abrir Capi Voz.bat'
$icon = Join-Path $PSScriptRoot 'capi-voz.ico'
$shortcutPath = Join-Path $DesktopPath 'Capi Voz.lnk'

if (-not (Test-Path -LiteralPath $DesktopPath -PathType Container)) {
    throw "A pasta do Desktop não foi encontrada: $DesktopPath"
}
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw "O iniciador do Capi Voz não foi encontrado: $launcher"
}
if (-not (Test-Path -LiteralPath $icon -PathType Leaf)) {
    throw "O ícone do Capi Voz não foi encontrado: $icon"
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $launcher
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = 'Inicia o aplicativo Capi Voz'
$shortcut.Save()

Write-Host 'Atalho do Capi Voz criado ou atualizado no Desktop.' -ForegroundColor Green
