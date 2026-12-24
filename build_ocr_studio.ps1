# build_ocr_studio.ps1 - build the standalone OCR crop/compare app (one .exe).
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File .\build_ocr_studio.ps1
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$app = Join-Path $root 'ocr_studio\app.py'
$out = Join-Path $root 'ThaiPost_OCR_Studio.exe'
$workRoot = Join-Path $root 'ocr_studio\build'
if (-not (Test-Path $app)) { throw "app.py not found: $app" }

# Locate rapidocr's bundled models.
$modelsDir = (& python -c "import os, rapidocr; print(os.path.join(os.path.dirname(rapidocr.__file__), 'models'))").Trim()
if (-not (Test-Path $modelsDir)) { throw "rapidocr models dir not found: $modelsDir" }

# Keep only the models the app actually uses, to avoid shipping ~300 MB of extras.
$keep = @('PP-OCRv6_det_small.onnx', 'PP-OCRv6_rec_small.onnx',
          'ch_ppocr_mobile_v2.0_cls_mobile.onnx', 'th_PP-OCRv5_rec_mobile.onnx')
foreach ($k in $keep) {
    if (-not (Test-Path (Join-Path $modelsDir $k))) {
        throw "Required model missing: $k (run the app once or the self-test to download it)"
    }
}
$backup = Join-Path $env:TEMP ("rapidocr_models_backup_" + $PID)
New-Item -ItemType Directory -Force $backup | Out-Null
$moved = @()
foreach ($f in Get-ChildItem $modelsDir -Filter '*.onnx') {
    if ($keep -notcontains $f.Name) {
        Move-Item $f.FullName (Join-Path $backup $f.Name) -Force
        $moved += $f.Name
    }
}

$oldPyInstallerSkip = $env:PYINSTALLER_CONFIG_DIR
try {
    if (Test-Path $workRoot) { Remove-Item $workRoot -Recurse -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force $workRoot | Out-Null
    if (Test-Path $out) { Remove-Item $out -Force -ErrorAction SilentlyContinue }

    $args = @(
        '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
        '--name', 'ThaiPost_OCR_Studio',
        '--distpath', $root,
        '--workpath', (Join-Path $workRoot 'work'),
        '--specpath', $workRoot,
        '--paths', (Join-Path $root 'ocr_studio'),
        '--collect-all', 'rapidocr',
        '--collect-all', 'onnxruntime',
        '--hidden-import', 'core'
    )
    # Keep the exe small: RapidOCR mentions optional engines (torch/paddle) and
    # some installed packages hook themselves in; none of these are needed here.
    foreach ($mod in @('torch', 'torchvision', 'torchaudio', 'scipy', 'pandas', 'sympy',
                       'networkx', 'matplotlib', 'pygame', 'IPython', 'jupyter', 'notebook',
                       'nbformat', 'sklearn', 'paddle', 'paddleocr', 'onnx', 'tensorflow',
                       'tensorboard', 'transformers', 'huggingface_hub', 'datasets', 'numba',
                       'llvmlite', 'pyarrow', 'zmq', 'PIL.ImageQt', 'PyQt5', 'PyQt6', 'PySide2',
                       'PySide6', 'wx')) {
        $args += @('--exclude-module', $mod)
    }
    $args += $app
    $pyOut = Join-Path $workRoot 'pyinstaller.out.txt'
    $pyErr = Join-Path $workRoot 'pyinstaller.err.txt'
    $argLine = ($args | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $proc = Start-Process -FilePath 'python' -ArgumentList $argLine -WorkingDirectory $root -PassThru -Wait `
        -RedirectStandardOutput $pyOut -RedirectStandardError $pyErr -NoNewWindow
    $code = $proc.ExitCode
    Get-Content $pyErr -Tail 12 -ErrorAction SilentlyContinue
    Get-Content $pyOut -Tail 5 -ErrorAction SilentlyContinue
    if ($code -ne 0) { throw "PyInstaller failed (exit $code) - see $pyErr" }
    if (-not (Test-Path $out)) { throw "Build finished but exe not found: $out" }
    $item = Get-Item $out
    Write-Output ("Built: {0} ({1:N1} MB)" -f $item.FullName, ($item.Length / 1MB))
}
finally {
    # Restore models we moved away.
    foreach ($name in $moved) {
        $src = Join-Path $backup $name
        if (Test-Path $src) { Move-Item $src (Join-Path $modelsDir $name) -Force -ErrorAction SilentlyContinue }
    }
    Remove-Item $backup -Recurse -Force -ErrorAction SilentlyContinue
    $env:PYINSTALLER_CONFIG_DIR = $oldPyInstallerSkip
}
