<#
.SYNOPSIS
    Build llama-cpp-python with CUDA kernels for the RTX 5080 (sm_120).

.DESCRIPTION
    Wheels published on PyPI do not contain Blackwell kernels.  Installing one
    of those gives a translator that runs entirely on the CPU - it works, and
    it is roughly thirty times slower.  There is no warning when this happens:
    the model loads, answers, and takes four minutes a page.

    The card is compute capability 12.0, which needs CUDA Toolkit 12.8 or
    newer.  Earlier toolkits do not know the architecture and the build fails
    with "Unsupported gpu architecture 'compute_120'".

    Run this in the project folder with the virtual environment already
    created.  Expect 15-40 minutes, mostly compiling.

.EXAMPLE
    .\tools\build_llama_cuda.ps1
    .\tools\build_llama_cuda.ps1 -Architectures "120;89"   # 5080 and 4090
#>
[CmdletBinding()]
param(
    [string]$Architectures = "120",
    [string]$Version = "0.3.16",
    [string]$Venv = ".\.venv",
    [switch]$KeepCache
)

$ErrorActionPreference = "Stop"

function Fail($message) { Write-Host "`n  $message" -ForegroundColor Red; exit 1 }
function Step($message) { Write-Host "`n== $message" -ForegroundColor Cyan }
function Note($message) { Write-Host "   $message" -ForegroundColor DarkGray }

Step "Checking the toolchain"

$python = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $python)) {
    Fail "No virtual environment at $Venv. Run .\setup.ps1 first."
}

$nvcc = Get-Command nvcc -ErrorAction SilentlyContinue
if (-not $nvcc) {
    Fail @"
nvcc was not found on PATH.

Install the CUDA Toolkit (12.8 or newer is required for sm_120):
    https://developer.nvidia.com/cuda-downloads

Then open a NEW terminal so PATH is picked up.
"@
}

$versionText = (& nvcc --version | Select-String "release").ToString()
if ($versionText -match "release (\d+)\.(\d+)") {
    $major = [int]$Matches[1]
    $minor = [int]$Matches[2]
    Note "CUDA Toolkit $major.$minor"
    if ($major -lt 12 -or ($major -eq 12 -and $minor -lt 8)) {
        Fail "CUDA $major.$minor cannot build for sm_120. Install 12.8 or newer."
    }
} else {
    Note "Could not read the CUDA version; continuing anyway."
}

if (-not (Get-Command cmake -ErrorAction SilentlyContinue)) {
    Fail @"
cmake was not found.

Install "Desktop development with C++" from the Visual Studio Build Tools:
    https://visualstudio.microsoft.com/visual-cpp-build-tools/
It brings both cmake and the MSVC compiler.
"@
}

# The build must see the MSVC toolchain.  Outside a Developer Prompt it
# usually does not, and the error that follows is confusing, so check early.
if (-not $env:VCINSTALLDIR) {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (Test-Path $vswhere) {
        $vsPath = & $vswhere -latest -products * `
            -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 `
            -property installationPath
        if ($vsPath) {
            Note "Visual Studio: $vsPath"
        } else {
            Fail "Visual Studio Build Tools are installed but the C++ workload is missing."
        }
    } else {
        Note "vswhere not found; assuming the compiler is on PATH."
    }
}

Step "Removing any CPU-only build already installed"
& $python -m pip uninstall -y llama-cpp-python 2>&1 | Out-Null

Step "Building llama-cpp-python $Version for sm_$Architectures"
Note "This compiles CUDA kernels and takes 15-40 minutes."

$env:CMAKE_ARGS = "-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=$Architectures"
$env:FORCE_CMAKE = "1"

$pipArgs = @("-m", "pip", "install", "llama-cpp-python==$Version", "--verbose")
if (-not $KeepCache) { $pipArgs += "--no-cache-dir" }

& $python @pipArgs
if ($LASTEXITCODE -ne 0) {
    Fail @"
The build failed.

Most common causes, in order:
  * the terminal was not opened after installing the CUDA Toolkit
  * CUDA is older than 12.8, so it does not know compute_120
  * the C++ workload is missing from the Build Tools
  * antivirus locked a file in the temporary build folder

The full compiler output is above.
"@
}

Step "Verifying the GPU is actually used"
& $python (Join-Path $PSScriptRoot "check_cuda.py")

Write-Host @"

Done.

Next:
  1. Put the .gguf files in .\models
  2. Start the model server:      .\tools\start_router.ps1
  3. Start the web service:       .\.venv\Scripts\python.exe run_server.py
  4. Open                         http://127.0.0.1:8765/

If check_cuda reported 0 GPU layers, the wheel is still a CPU build:
re-run this script and read the compiler output for the first error.
"@ -ForegroundColor Green
