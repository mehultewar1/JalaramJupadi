param(
    [Parameter(Mandatory = $true)]
    [string]$Root
)

$Root = $Root.TrimEnd("\")
$shell = New-Object -ComObject WScript.Shell
$shortcutPath = Join-Path $Root "Jalaram Receipt OCR.lnk"
$launcher = Join-Path $Root "Jalaram Receipt OCR.exe"
$script = Join-Path $Root "start-silent.vbs"
$icon = Join-Path $Root "icon.ico"

$shortcut = $shell.CreateShortcut($shortcutPath)
if (Test-Path $launcher) {
    $shortcut.TargetPath = $launcher
    $shortcut.Arguments = ""
} else {
    $shortcut.TargetPath = Join-Path $env:SystemRoot "System32\wscript.exe"
    $shortcut.Arguments = "//nologo `"$script`""
}
$shortcut.WorkingDirectory = $Root
if (Test-Path $icon) {
    $shortcut.IconLocation = "$icon,0"
}
$shortcut.Description = "Start Jalaram Receipt OCR"
$shortcut.WindowStyle = 7
$shortcut.Save()
