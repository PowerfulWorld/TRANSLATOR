<#
.SYNOPSIS
    Start llama-server in router mode: one process, several models.

.DESCRIPTION
    Translating a scanned document needs two models - a vision model to read
    the page and a translation model to render it.  Loading each into its own
    process means two CUDA contexts and two claims on the same 16 GB, and the
    second one loses.  Router mode keeps them in one process and swaps between
    them on demand.

    Models are addressed by the file name without .gguf, so name them for what
    they are.  This script expects, in -ModelsDir:

        translator.gguf          Hy-MT2-7B-Q8_0, renamed
        ocr.gguf                 GLM-OCR-Q8_0, renamed
        mmproj-ocr.gguf          its projector (NOT a model in its own right)

    The server binds to 127.0.0.1 and must stay that way.  It has no
    authentication of any kind.  Only Flask faces outward.

.EXAMPLE
    .\tools\start_router.ps1
    .\tools\start_router.ps1 -ModelsDir D:\models -Port 8080
#>
[CmdletBinding()]
param(
    [string]$ModelsDir = ".\models",
    [string]$LlamaServer = "",
    [int]$Port = 8080,
    [int]$MaxModels = 3,
    [int]$ContextSize = 8192,
    [int]$GpuLayers = 999
)

$ErrorActionPreference = "Stop"

function Fail($message) { Write-Host "`n  $message" -ForegroundColor Red; exit 1 }

if (-not (Test-Path $ModelsDir)) {
    Fail "No model folder at $ModelsDir. Create it and put the .gguf files there."
}

# Find llama-server: explicit path, PATH, or next to the project.
if (-not $LlamaServer) {
    $candidate = Get-Command llama-server -ErrorAction SilentlyContinue
    if ($candidate) {
        $LlamaServer = $candidate.Source
    } else {
        foreach ($guess in @(".\llama.cpp\build\bin\Release\llama-server.exe",
                             ".\llama.cpp\build\bin\llama-server.exe",
                             ".\bin\llama-server.exe")) {
            if (Test-Path $guess) { $LlamaServer = (Resolve-Path $guess).Path; break }
        }
    }
}
if (-not $LlamaServer -or -not (Test-Path $LlamaServer)) {
    Fail @"
llama-server.exe was not found.

Either build llama.cpp with CUDA:

    git clone https://github.com/ggml-org/llama.cpp
    cd llama.cpp
    cmake -B build -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=120
    cmake --build build --config Release -j

or pass the path directly:

    .\tools\start_router.ps1 -LlamaServer C:\llama.cpp\build\bin\Release\llama-server.exe
"@
}

$models = Get-ChildItem -Path $ModelsDir -Filter *.gguf -ErrorAction SilentlyContinue
if (-not $models) { Fail "No .gguf files in $ModelsDir." }

Write-Host "Models found:" -ForegroundColor Cyan
foreach ($model in $models) {
    $size = [math]::Round($model.Length / 1GB, 1)
    $role = if ($model.BaseName -like "mmproj*") { "  (projector)" } else { "" }
    Write-Host ("   {0,-28} {1,5} GB{2}" -f $model.BaseName, $size, $role)
}

# Anything but localhost exposes an unauthenticated model server.
$listen = "127.0.0.1"

$arguments = @(
    "--models-dir", (Resolve-Path $ModelsDir).Path,
    "--models-max", $MaxModels,
    "--host", $listen,
    "--port", $Port,
    "--ctx-size", $ContextSize,
    "--n-gpu-layers", $GpuLayers,
    # GLM-OCR produces garbage with flash attention on, and the flag is
    # per-process here, so it stays off for everything.  The translation
    # model loses a little speed; correctness wins.
    "--flash-attn", "off"
)

Write-Host "`nStarting llama-server on http://${listen}:${Port}" -ForegroundColor Cyan
Write-Host "   $LlamaServer $($arguments -join ' ')" -ForegroundColor DarkGray
Write-Host @"

Then point the translator at it - in settings.json:

    "model": { "backend": "server",
               "server_endpoint": "http://127.0.0.1:$Port/v1/chat/completions",
               "server_model": "translator" }

Leave this window open; Ctrl+C stops the server.
"@ -ForegroundColor DarkGray

& $LlamaServer @arguments
