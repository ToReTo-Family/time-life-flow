$ErrorActionPreference = 'Stop'
$project = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$python = Join-Path $project '.venv\Scripts\pythonw.exe'
$launcher = Join-Path $project 'launch.pyw'
$icon = Join-Path $project 'src\time_life_flow\time-life-flow.ico'
foreach ($file in @($python, $launcher, $icon)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Required file missing: $file"
    }
}
$shell = New-Object -ComObject WScript.Shell
$shortcutPath = Join-Path $desktop 'Time Life Flow.lnk'
$shortcut = $shell.CreateShortcut($shortcutPath)
if ((Test-Path -LiteralPath $shortcutPath) -and
    ($shortcut.TargetPath -ne $python -or $shortcut.Arguments -ne ('"{0}"' -f $launcher))) {
    throw "A different shortcut already exists: $shortcutPath"
}
$shortcut.TargetPath = $python
$shortcut.Arguments = '"{0}"' -f $launcher
$shortcut.WorkingDirectory = $project
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = 'Time Life Flow'
$shortcut.Save()
$saved = $shell.CreateShortcut($shortcutPath)
if ($saved.TargetPath -ne $python -or $saved.Arguments -ne ('"{0}"' -f $launcher)) {
    throw "Shortcut verification failed: $shortcutPath"
}
Write-Output $shortcutPath
