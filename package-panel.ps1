# Packages panel/io.github.tecnotutostv.quietcut_premierepro.ccx (and optionally installs it via Adobe UPIA).
# Usage:
#   powershell -ExecutionPolicy Bypass -File package-panel.ps1
#   powershell -ExecutionPolicy Bypass -File package-panel.ps1 -BumpPatch -Install
param(
  [switch]$BumpPatch,
  [switch]$Install
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$ccx = Join-Path $root "panel\io.github.tecnotutostv.quietcut_premierepro.ccx"

if ($BumpPatch) {
  $utf8 = New-Object Text.UTF8Encoding $false
  $manifestPath = Join-Path $root "panel\manifest.json"
  $m = [IO.File]::ReadAllText($manifestPath)
  $match = [regex]::Match($m, '"version": "(\d+)\.(\d+)\.(\d+)"')
  $prev = "$($match.Groups[1].Value).$($match.Groups[2].Value).$($match.Groups[3].Value)"
  $next = "$($match.Groups[1].Value).$($match.Groups[2].Value).$([int]$match.Groups[3].Value + 1)"
  [IO.File]::WriteAllText($manifestPath, $m.Replace("`"version`": `"$prev`"", "`"version`": `"$next`""), $utf8)
  $indexPath = Join-Path $root "panel\index.js"
  $js = [IO.File]::ReadAllText($indexPath)
  [IO.File]::WriteAllText($indexPath, $js.Replace("PANEL_VERSION = `"$prev`"", "PANEL_VERSION = `"$next`""), $utf8)
  Write-Host "Bumped panel version: $prev -> $next"
}

if (Test-Path $ccx) { Remove-Item $ccx }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::Open($ccx, "Create")
foreach ($f in "manifest.json", "index.html", "index.js") {
  [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, (Join-Path $root "panel\$f"), $f)
}
$zip.Dispose()
Write-Host "Packaged UXP plugin: $ccx"

if ($Install) {
  $upia = "C:\Program Files\Common Files\Adobe\Adobe Desktop Common\RemoteComponents\UPI\UnifiedPluginInstallerAgent\UnifiedPluginInstallerAgent.exe"
  if (Test-Path $upia) {
    for ($i = 0; $i -lt 4 -and ((& $upia /list all 2>$null) -match "QuietCut"); $i++) {
      & $upia /remove "QuietCut" | Out-Null
    }
    & $upia /install $ccx
  } else {
    Write-Host "Adobe UnifiedPluginInstallerAgent not found at default path; double-click $ccx to install."
  }
}
