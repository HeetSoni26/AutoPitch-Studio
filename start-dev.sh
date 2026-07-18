#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════════
# AutoPitch Studio — Local Dev Quick-Start (Windows: run in Git Bash or WSL)
# ══════════════════════════════════════════════════════════════════════════════
set -e

echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║         AutoPitch Studio — Dev Quick-Start          ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""

# ── 1. Copy env if missing ────────────────────────────────────────────────────
if [ ! -f .env ]; then
  cp env.example .env
  echo "✅ Created .env from env.example (SQLite + local storage, no creds needed)"
fi

# ── 2. Install Python deps ────────────────────────────────────────────────────
echo ""
echo "📦 Installing Python dependencies…"
cd backend
pip install --quiet -r requirements.txt
cd ..

# ── 3. Install Node deps for PPTX service ────────────────────────────────────
echo ""
echo "📦 Installing Node dependencies for PPTX service…"
cd pptx-service
npm install --silent
cd ..

# ── 4. Pull Ollama model (if ollama is installed) ─────────────────────────────
if command -v ollama &> /dev/null; then
  echo ""
  echo "🤖 Pulling Ollama llama3 model (first time ~4GB, then cached)…"
  ollama pull llama3 || echo "⚠  ollama pull failed — check Ollama is running: ollama serve"
else
  echo ""
  echo "ℹ  Ollama not found. Install from https://ollama.com/download"
  echo "   Then run: ollama pull llama3"
  echo "   The pipeline will fall back to stub mode until Ollama is available."
fi

# ── 5. Download Whisper base model ────────────────────────────────────────────
echo ""
echo "🎙 Pre-downloading Whisper 'base' model…"
python -c "import whisper; whisper.load_model('base'); print('✅ Whisper base model ready')" \
  || echo "⚠  Whisper not yet installed — run: pip install openai-whisper"

# ── 6. Start services in parallel ────────────────────────────────────────────
echo ""
echo "🚀 Starting all services…"
echo ""
echo "  → Backend API    : http://localhost:8000"
echo "  → PPTX Service   : http://localhost:4100"
echo "  → UI Preview     : open apps/web/index.html in browser"
echo ""

# Start PPTX microservice in background
cd pptx-service
node server.js &
PPTX_PID=$!
cd ..

# Start Celery worker in background
cd backend
celery -A app.worker.celery_app worker --loglevel=WARNING --concurrency=1 &
CELERY_PID=$!

# Start FastAPI (foreground — ctrl+c to stop all)
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# Cleanup on exit
kill $PPTX_PID $CELERY_PID 2>/dev/null || true
