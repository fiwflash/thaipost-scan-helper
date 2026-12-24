# build.ps1 - compile src\ThaiPost_ScanHelper.ahk into a single standalone exe.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$src = Join-Path $root 'src\ThaiPost_ScanHelper.ahk'
$out = Join-Path $root 'ThaiPost_ScanHelper.exe'
$compiler = 'C:\Program Files\AutoHotkey\Compiler\Ahk2Exe.exe'
$base = 'C:\Program Files\AutoHotkey\v2\AutoHotkey32.exe'   # x86: works on 32-bit and 64-bit Windows

if (-not (Test-Path $src)) { throw "Source not found: $src" }
if (-not (Test-Path $compiler)) { throw "Ahk2Exe not found: $compiler" }
if (-not (Test-Path $base)) { throw "AutoHotkey v2 x86 base not found: $base" }

# Make sure the script is UTF-8 with BOM so Thai text survives all tooling.
$bytes = [IO.File]::ReadAllBytes($src)
if (-not ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)) {
    $text = [IO.File]::ReadAllText($src, [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText($src, $text, [Text.UTF8Encoding]::new($true))
}

& $compiler /in $src /out $out /base $base /compress 0 /silent verbose 2>&1 | ForEach-Object { $_.ToString() }
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $out)) { throw "Compile failed (exit $LASTEXITCODE)" }

$item = Get-Item $out
Write-Output ("Built: {0} ({1:N0} bytes)" -f $item.FullName, $item.Length)
exit 0
