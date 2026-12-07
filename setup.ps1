<#
.SYNOPSIS
    Sets up the local translator on this machine.

.DESCRIPTION
    Creates the virtual environment, installs the dependencies (from the bundled
    wheelhouse when there is no internet), and checks what is still missing.
    The CUDA build of llama-cpp-python is NOT done here: it needs the Visual
    Studio build environment, so it stays a deliberate step - see docs/INSTALL.md.

.EXAMPLE
    .\setup.ps1
    .\setup.ps1 -Offline
    .\setup.ps1 -CreateShortcut
#>
[CmdletBinding()]
param(
    [switch]$Offline,
    [switch]$CreateShortcut,
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$venv = Join-Path $root ".venv"
$python = Join-Path $venv "Scripts\python.exe"

function Write-Step($text) { Write-Host "`n=== $text ===" -ForegroundColor Cyan }
function Write-Ok($text)   { Write-Host "  [ok] $text" -ForegroundColor Green }
function Write-Warn($text) { Write-Host "  [!]  $text" -ForegroundColor Yellow }
function Write-Bad($text)  { Write-Host "  [x]  $text" -ForegroundColor Red }

# ---------------------------------------------------------------- Python
Write-Step "Python"
if (-not $PythonExe) {
    foreach ($candidate in @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
                             "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
                             "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe")) {
        if (Test-Path $candidate) { $PythonExe = $candidate; break }
    }
}
if (-not $PythonExe) {
    $found = Get-Command py -ErrorAction SilentlyContinue
    if ($found) {
        foreach ($version in @("3.12", "3.11", "3.10")) {
            $probe = & py "-$version" -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $probe) { $PythonExe = $probe.Trim(); break }
        }
    }
}
if (-not $PythonExe) {
    Write-Bad "Python 3.10-3.12 not found. Install it: winget install Python.Python.3.12"
    exit 1
}
$version = & $PythonExe --version
Write-Ok "$version  ($PythonExe)"

# ---------------------------------------------------------------- venv
Write-Step "Virtual environment"
if (Test-Path $python) {
    Write-Ok "already exists: $venv"
} else {
    & $PythonExe -m venv $venv
    Write-Ok "created: $venv"
}
& $python -m pip install --upgrade pip --quiet
Write-Ok "pip is current"

# ---------------------------------------------------------------- packages
Write-Step "Dependencies"
$requirements = Join-Path $root "requirements.txt"
$wheelhouse = Join-Path $root "wheelhouse"
if ($Offline -or (Test-Path $wheelhouse)) {
    if (-not (Test-Path $wheelhouse)) {
        Write-Bad "-Offline was given but there is no wheelhouse folder"
        exit 1
    }
    Write-Host "  installing from the bundled wheelhouse (no internet needed)"
    & $python -m pip install --no-index --find-links $wheelhouse -r $requirements --quiet
} else {
    & $python -m pip install -r $requirements --quiet
}
if ($LASTEXITCODE -ne 0) { Write-Bad "dependency installation failed"; exit 1 }
Write-Ok "Python packages installed"

# ---------------------------------------------------------------- checks
Write-Step "Environment checks"

$gpu = $null
try { $gpu = & nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>$null } catch {}
if ($gpu) { Write-Ok "GPU: $gpu" } else { Write-Warn "no NVIDIA GPU detected - the model will run on the CPU" }

$cuda = & $python -c @"
try:
    import llama_cpp, sys
    supported = False
    for name in ('llama_supports_gpu_offload', 'llama_backend_supports_gpu_offload'):
        fn = getattr(llama_cpp, name, None)
        if callable(fn):
            supported = bool(fn()); break
    print('CUDA' if supported else 'CPU')
except ImportError:
    print('MISSING')
"@ 2>$null
switch ($cuda.Trim()) {
    "CUDA"    { Write-Ok "llama-cpp-python is built with CUDA" }
    "CPU"     { Write-Warn "llama-cpp-python is a CPU-only build - rebuild it, see docs/INSTALL.md section 3" }
    "MISSING" { Write-Warn "llama-cpp-python is not installed - see docs/INSTALL.md section 3" }
    default   { Write-Warn "could not determine the llama-cpp-python build" }
}

$tesseract = $null
foreach ($candidate in @("C:\Program Files\Tesseract-OCR\tesseract.exe",
                         "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe")) {
    if (Test-Path $candidate) { $tesseract = $candidate; break }
}
if (-not $tesseract) { $found = Get-Command tesseract -ErrorAction SilentlyContinue; if ($found) { $tesseract = $found.Source } }
if ($tesseract) {
    $languages = & $tesseract --list-langs 2>&1 | Select-Object -Skip 1
    $missing = @("rus", "eng") | Where-Object { $languages -notcontains $_ }
    if ($missing) { Write-Warn "Tesseract found, but these language packs are missing: $($missing -join ', ')" }
    else { Write-Ok "Tesseract with rus+eng: $tesseract" }
} else {
    Write-Warn "Tesseract not found - OCR for damaged PDFs will be unavailable (docs/INSTALL.md section 5)"
}

$models = Get-ChildItem -Path (Join-Path $root "models") -Filter *.gguf -ErrorAction SilentlyContinue
if ($models) {
    foreach ($model in $models) { Write-Ok ("model: {0} ({1:N1} GB)" -f $model.Name, ($model.Length / 1GB)) }
} else {
    Write-Warn "no .gguf model yet - run: .\.venv\Scripts\python.exe tools\download_model.py gemma3-12b"
}

$fonts = Join-Path $root "assets\fonts\LiberationSerif-Regular.ttf"
if (Test-Path $fonts) { Write-Ok "output fonts are in place" } else { Write-Bad "assets\fonts is missing - PDF output will be unreadable" }

# ---------------------------------------------------------------- self test
Write-Step "Self test"
& $python -m pytest (Join-Path $root "tests") -q --no-header 2>&1 | Select-Object -Last 3
if ($LASTEXITCODE -eq 0) { Write-Ok "tests passed" } else { Write-Warn "some tests failed - see the output above" }

# ---------------------------------------------------------------- shortcut
if ($CreateShortcut) {
    Write-Step "Desktop shortcut"
    $shortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "Локальный переводчик.lnk"
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($shortcut)
    $link.TargetPath = Join-Path $venv "Scripts\pythonw.exe"
    $link.Arguments = "`"$(Join-Path $root 'run_gui.py')`""
    $link.WorkingDirectory = $root
    $link.IconLocation = "$env:SystemRoot\System32\shell32.dll,165"
    $link.Description = "Локальный переводчик документов"
    $link.Save()
    Write-Ok $shortcut
}

Write-Host "`nReady. Start the application with:" -ForegroundColor Cyan
Write-Host "  .\.venv\Scripts\pythonw.exe run_gui.py`n"
