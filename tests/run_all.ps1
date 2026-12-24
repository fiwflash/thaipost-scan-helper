param(
    [string]$Browser = "C:\Program Files\Google\Chrome\Application\chrome.exe",
    [int]$Port = 18765
)

$ErrorActionPreference = 'Stop'
$testsDir = $PSScriptRoot
$root = Split-Path -Parent $testsDir
$exe = Join-Path $root 'ThaiPost_ScanHelper.exe'
$driver = Join-Path $testsDir 'drive_tests.ahk'
$server = Join-Path $testsDir 'scan_server.py'
$log = Join-Path $testsDir 'scan_log.tsv'
$result = Join-Path $testsDir 'driver_result.txt'
$serverErr = Join-Path $testsDir 'server_err.txt'
$serverOut = Join-Path $testsDir 'server_out.txt'
$driverOut = Join-Path $testsDir 'driver_stdout.txt'
$driverErr = Join-Path $testsDir 'driver_stderr.txt'
$profileDir = Join-Path $env:TEMP ("PUSScanHelperTestProfile_" + $PID)
$ahk = 'C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe'

foreach ($f in @($log, $result, $serverErr, $serverOut, $driverOut, $driverErr)) {
    if (Test-Path $f) { Remove-Item $f -Force }
}
if (Test-Path $profileDir) { Remove-Item $profileDir -Recurse -Force -ErrorAction SilentlyContinue }

if (-not (Test-Path $exe)) { throw "EXE not found: $exe" }
if (-not (Test-Path $Browser)) { throw "Browser not found: $Browser" }

# Use a copy in an isolated folder to prove the exe is standalone (no neighboring files).
$isolated = Join-Path $env:TEMP ("PUSScanHelperStandalone_" + $PID)
New-Item -ItemType Directory -Force $isolated | Out-Null
Copy-Item $exe (Join-Path $isolated 'ThaiPost_ScanHelper.exe') -Force
$exe = Join-Path $isolated 'ThaiPost_ScanHelper.exe'

$serverProc = $null
$browserProc = $null
$driverProc = $null
$exitCode = 1

try {
    $python = (Get-Command python).Source
    $serverProc = Start-Process -FilePath $python -ArgumentList @("`"$server`"", "$Port", "`"$log`"") -PassThru -WindowStyle Hidden -RedirectStandardError $serverErr -RedirectStandardOutput $serverOut

    $ready = $false
    for ($i = 0; $i -lt 50; $i++) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$Port/ping" -TimeoutSec 1
            if ($r.StatusCode -eq 200) { $ready = $true; break }
        } catch { }
        Start-Sleep -Milliseconds 150
    }
    if (-not $ready) { throw "Test HTTP server did not start: $(Get-Content $serverErr -Raw -ErrorAction SilentlyContinue)" }

    $browserArgs = @(
        "--user-data-dir=`"$profileDir`"",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--disable-session-crashed-bubble",
        "--disable-features=Translate,msEdgeTranslate,msEdgeSidebarV2",
        "--app=http://127.0.0.1:$Port/",
        "--window-size=900,640",
        "--window-position=80,80"
    )
    $browserProc = Start-Process -FilePath $Browser -ArgumentList $browserArgs -PassThru
    Start-Sleep -Seconds 2

    $argList = @('/ErrorStdOut=UTF-8', "`"$driver`"", "`"$exe`"", "`"$log`"", "`"$result`"")
    $driverProc = Start-Process -FilePath $ahk -ArgumentList $argList -PassThru -RedirectStandardOutput $driverOut -RedirectStandardError $driverErr
    if (-not $driverProc.WaitForExit(120000)) {
        try { $driverProc.Kill() } catch { }
        throw "Test driver timed out after 120 seconds"
    }
    $exitCode = $driverProc.ExitCode

    if (Test-Path $result) {
        Get-Content $result -Encoding UTF8 | ForEach-Object { Write-Output $_ }
    } else {
        Write-Output "NO RESULT FILE (driver exit code $exitCode)"
    }
    if (Test-Path $driverErr) {
        $err = Get-Content $driverErr -Raw
        if ($err) { Write-Output "--- driver stderr ---`n$err" }
    }
    if (Test-Path $driverOut) {
        $o = Get-Content $driverOut -Raw
        if ($o) { Write-Output "--- driver stdout ---`n$o" }
    }
} catch {
    Write-Output ("TEST RUNNER ERROR: " + $_.Exception.Message)
    if (Test-Path $serverErr) {
        $se = Get-Content $serverErr -Raw -ErrorAction SilentlyContinue
        if ($se) { Write-Output "--- server stderr ---`n$se" }
    }
    $exitCode = 2
} finally {
    try { if ($driverProc -and -not $driverProc.HasExited) { $driverProc.Kill() } } catch { }
    try { Get-Process -Name 'ThaiPost_ScanHelper' -ErrorAction SilentlyContinue | Stop-Process -Force } catch { }
    if ($browserProc) {
        try { & taskkill.exe /PID $browserProc.Id /T /F 2>$null | Out-Null } catch { }
    }
    try {
        Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($profileDir) } | ForEach-Object {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
    } catch { }
    if ($serverProc) {
        try { if (-not $serverProc.HasExited) { $serverProc.Kill() } } catch { }
    }
    Start-Sleep -Milliseconds 400
    try { Remove-Item $profileDir -Recurse -Force -ErrorAction SilentlyContinue } catch { }
    try { Remove-Item $isolated -Recurse -Force -ErrorAction SilentlyContinue } catch { }
}

exit $exitCode
