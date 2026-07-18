# ==============================================================================
# AutoPitch Studio - Windows Local Dev Quickstart (PowerShell)
# Run: .\start-dev.ps1
# ==============================================================================

Write-Host ""
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host "         AutoPitch Studio - Dev Quick-Start           " -ForegroundColor Cyan
Write-Host "======================================================" -ForegroundColor Cyan
Write-Host ""

$ROOT = $PSScriptRoot

# -- 1. .env -------------------------------------------------------------------
if (-not (Test-Path "$ROOT\.env")) {
    Copy-Item "$ROOT\env.example" "$ROOT\.env"
    Write-Host "[OK] Created .env from env.example" -ForegroundColor Green
}

# -- 2. Python deps ------------------------------------------------------------
Write-Host "[WAIT] Setting up Python build tools (setuptools<70.0.0 for Whisper compat)..." -ForegroundColor Yellow
python -m pip install "setuptools<70.0.0" wheel --quiet
Write-Host "[WAIT] Installing Python backend dependencies..." -ForegroundColor Yellow
Set-Location "$ROOT\backend"
pip install -r requirements.txt --no-build-isolation --quiet
if ($LASTEXITCODE -ne 0) { Write-Host "[ERROR] pip install failed" -ForegroundColor Red; exit 1 }

# -- 3. Node deps --------------------------------------------------------------
Write-Host "[WAIT] Installing PPTX microservice dependencies..." -ForegroundColor Yellow
Set-Location "$ROOT\pptx-service"
npm install --silent
if ($LASTEXITCODE -ne 0) { Write-Host "[ERROR] npm install failed" -ForegroundColor Red; exit 1 }

# -- 4. Ollama model -----------------------------------------------------------
$ollamaInstalled = Get-Command ollama -ErrorAction SilentlyContinue
if ($null -ne $ollamaInstalled) {
    Write-Host "[WAIT] Ollama is installed. (Skipping local model download so backend can start instantly)..." -ForegroundColor Yellow
    # ollama pull llama3
}
if ($null -eq $ollamaInstalled) {
    Write-Host "[INFO] Ollama not found. Install from: https://ollama.com/download" -ForegroundColor DarkYellow
    Write-Host "       Then run: ollama pull llama3" -ForegroundColor DarkYellow
    Write-Host "       Pipeline will use stub mode until Ollama is available." -ForegroundColor DarkYellow
}

# -- 5. Whisper model pre-download ---------------------------------------------
Write-Host "[WAIT] Pre-downloading Whisper base model..." -ForegroundColor Yellow
Set-Location "$ROOT\backend"
python -c "import whisper; whisper.load_model('base'); print('Whisper base ready')" 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "[WARN] Whisper not installed yet. Run: pip install openai-whisper" -ForegroundColor DarkYellow
}

# -- 6. Start services ---------------------------------------------------------
Write-Host ""
Write-Host "[START] Starting all AutoPitch Studio services..." -ForegroundColor Green
Write-Host "   Backend API  -> http://127.0.0.1:8000" -ForegroundColor Cyan
Write-Host "   PPTX Service -> http://127.0.0.1:4100" -ForegroundColor Cyan
Write-Host "   UI           -> http://127.0.0.1:3000" -ForegroundColor Cyan
Write-Host ""

# UI server in a new terminal window
Set-Location "$ROOT\apps\web"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "python -m http.server 3000" -WindowStyle Normal

# PPTX service in a new terminal window
Set-Location "$ROOT\pptx-service"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "node server.js" -WindowStyle Normal

# Celery worker in a new terminal window
Set-Location "$ROOT\backend"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "celery -A app.worker.celery_app worker --loglevel=INFO --concurrency=1" -WindowStyle Normal

# FastAPI in current window (foreground)
Set-Location "$ROOT\backend"
Write-Host "Starting FastAPI backend (Ctrl+C to stop)..." -ForegroundColor Green
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
