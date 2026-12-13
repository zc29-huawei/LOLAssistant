# Install PyTorch CUDA 12.8 (for NVIDIA RTX 5060 Blackwell) + FlagEmbedding
# Run from D:\LOLassistent:
#   .\backend\scripts\install_gpu_models.ps1

$ErrorActionPreference = "Stop"
$venvPip = Join-Path $PSScriptRoot "..\.venv\Scripts\pip.exe"

if (-not (Test-Path $venvPip)) {
    Write-Error "Virtual environment not found at $venvPip. Create backend\.venv first."
    exit 1
}

Write-Host "Installing PyTorch CUDA 12.8 wheels for NVIDIA RTX 5060..." -ForegroundColor Cyan
& $venvPip install torch torchvision --index-url https://download.pytorch.org/whl/cu128

Write-Host "Installing FlagEmbedding for BAAI/bge-m3 and BAAI/bge-reranker-v2-m3..." -ForegroundColor Cyan
& $venvPip install "FlagEmbedding>=1.2.11"

Write-Host "Verifying CUDA availability..." -ForegroundColor Green
$venvPython = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
& $venvPython -c "import torch; print('PyTorch:', torch.__version__, 'CUDA available:', torch.cuda.is_available(), 'GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"
