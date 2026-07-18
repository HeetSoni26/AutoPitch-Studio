/**
 * AutoPitch Studio — Frontend Application
 *
 * Real integrations:
 *  - Voice recording via MediaRecorder API → POST /api/transcribe (Whisper STT)
 *  - POST /api/quick-generate → returns project_id
 *  - Polls GET /api/projects/{id}/status every 2s
 *  - Updates pipeline steps, progress bar, output cards
 *  - Shows download links when assets are ready
 *  - Backend health check on load
 */

'use strict';

/* ── Configuration ────────────────────────────────────────────────────────── */
const API_BASE     = '/api';   // same origin — no CORS, no fetch blocks
const POLL_INTERVAL = 2000; // ms

/* ── Pipeline step definitions ────────────────────────────────────────────── */
const PIPELINE_STEPS = [
  { id: 'llm',    name: 'Voice + NLP',     desc: 'Whisper STT · LLM JSON structuring' },
  { id: 'brand',  name: 'Brand tokens',    desc: 'Style Dictionary compiles palette' },
  { id: 'svg',    name: 'SVG assets',      desc: 'Charts & abstract shape generation' },
  { id: 'pptx',   name: 'PPTX deck',       desc: 'PptxGenJS builds editable slides' },
  { id: 'video',  name: 'Video scenes',    desc: 'ComfyUI + AnimateDiff render clips' },
  { id: 'audio',  name: 'Audio + subs',    desc: 'TTS voiceover, subtitle generation' },
  { id: 'ffmpeg', name: 'FFmpeg export',   desc: '1080p montage · sync · captions' },
];

/* ── Status → step index mapping ──────────────────────────────────────────── */
const STATUS_TO_STEP = {
  queued:          -1,
  processing:       0,
  llm_structuring:  0,
  brand_tokens:     1,
  svg_assets:       2,
  pptx_building:    3,
  deck_ready:       3,
  video_rendering:  4,
  audio_synthesis:  5,
  ffmpeg_compose:   6,
  completed:        7,
  failed:          -1,
};

/* ── State ────────────────────────────────────────────────────────────────── */
let currentProjectId  = null;
let pollTimer         = null;
let mediaRecorder     = null;
let audioChunks       = [];
let isRecording       = false;
let selectedPrimary   = '#0F766E';
let selectedSecondary = '#F59E0B';

/* ── DOM refs ─────────────────────────────────────────────────────────────── */
const $ = id => document.getElementById(id);
const promptEl        = $('prompt');
const companyEl       = $('company');
const llmProviderEl   = $('llmProvider');
const helperEl        = $('helper');
const recordBtn       = $('recordButton');
const voiceBar        = $('voiceBar');
const voiceStatus     = $('voiceStatus');
const generateBtn     = $('generateButton');
const sampleBtn       = $('sampleButton');
const pipelineEl      = $('pipelineSteps');
const progressFill    = $('progressFill');
const projectBadge    = $('projectBadge');
const pptxStatusEl    = $('pptxStatus');
const mp4StatusEl     = $('mp4Status');
const svgStatusEl     = $('svgStatus');
const pptxDownload    = $('pptxDownload');
const mp4Download     = $('mp4Download');
const svgDownload     = $('svgDownload');
const apiStatusEl     = $('apiStatus');
const apiLabelEl      = $('apiLabel');
const colorPrimaryEl  = $('colorPrimary');
const colorSecondaryEl= $('colorSecondary');

/* ═══════════════════════════════════════════════════════════════════════════
   Background canvas — animated particle mesh
   ═══════════════════════════════════════════════════════════════════════════ */
(function initCanvas() {
  const canvas = $('bgCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  let W, H;
  const particles = [];
  const COUNT = 60;

  function resize() {
    W = canvas.width  = window.innerWidth;
    H = canvas.height = window.innerHeight;
  }

  function makeParticle() {
    return {
      x: Math.random() * W,
      y: Math.random() * H,
      vx: (Math.random() - 0.5) * 0.3,
      vy: (Math.random() - 0.5) * 0.3,
      r: Math.random() * 1.8 + 0.4,
      opacity: Math.random() * 0.5 + 0.1,
    };
  }

  resize();
  window.addEventListener('resize', resize);
  for (let i = 0; i < COUNT; i++) particles.push(makeParticle());

  function draw() {
    ctx.clearRect(0, 0, W, H);
    // Draw connections
    for (let i = 0; i < particles.length; i++) {
      for (let j = i + 1; j < particles.length; j++) {
        const dx = particles[i].x - particles[j].x;
        const dy = particles[i].y - particles[j].y;
        const dist = Math.sqrt(dx * dx + dy * dy);
        if (dist < 160) {
          ctx.beginPath();
          ctx.strokeStyle = `rgba(15,118,110,${(1 - dist / 160) * 0.12})`;
          ctx.lineWidth = 1;
          ctx.moveTo(particles[i].x, particles[i].y);
          ctx.lineTo(particles[j].x, particles[j].y);
          ctx.stroke();
        }
      }
    }
    // Draw dots
    for (const p of particles) {
      p.x += p.vx;
      p.y += p.vy;
      if (p.x < 0 || p.x > W) p.vx *= -1;
      if (p.y < 0 || p.y > H) p.vy *= -1;
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(15,118,110,${p.opacity})`;
      ctx.fill();
    }
    requestAnimationFrame(draw);
  }
  draw();
})();

/* ═══════════════════════════════════════════════════════════════════════════
   Pipeline renderer
   ═══════════════════════════════════════════════════════════════════════════ */
function renderPipeline(activeIndex = -1) {
  pipelineEl.innerHTML = PIPELINE_STEPS.map((step, i) => {
    const isDone   = i < activeIndex;
    const isActive = i === activeIndex;
    const cls      = isDone ? 'done' : isActive ? 'active' : '';
    return `
      <div class="pipeline-step ${cls}" role="listitem" aria-label="${step.name}: ${isDone ? 'complete' : isActive ? 'in progress' : 'pending'}">
        <div class="step-dot"></div>
        <span class="step-name">${step.name}</span>
        <span class="step-desc">${step.desc}</span>
      </div>`;
  }).join('');

  // Progress bar
  const pct = activeIndex < 0 ? 0 : Math.round((activeIndex / PIPELINE_STEPS.length) * 100);
  progressFill.style.width = `${pct}%`;
}

/* ═══════════════════════════════════════════════════════════════════════════
   Brand kit
   ═══════════════════════════════════════════════════════════════════════════ */
function applyBrand(primary, secondary) {
  selectedPrimary   = primary;
  selectedSecondary = secondary;
  document.documentElement.style.setProperty('--primary', primary);
  document.documentElement.style.setProperty('--secondary', secondary);
  document.documentElement.style.setProperty(
    '--primary-glow', hexToRgba(primary, 0.35)
  );
  document.documentElement.style.setProperty(
    '--secondary-glow', hexToRgba(secondary, 0.28)
  );
  document.documentElement.style.setProperty(
    '--primary-dim', hexToRgba(primary, 0.12)
  );
  colorPrimaryEl.value   = primary;
  colorSecondaryEl.value = secondary;
}

function hexToRgba(hex, a) {
  const h = hex.replace('#', '');
  const r = parseInt(h.slice(0,2),16);
  const g = parseInt(h.slice(2,4),16);
  const b = parseInt(h.slice(4,6),16);
  return `rgba(${r},${g},${b},${a})`;
}

document.querySelectorAll('.swatch').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.swatch').forEach(b => {
      b.classList.remove('active');
      b.setAttribute('aria-checked', 'false');
    });
    btn.classList.add('active');
    btn.setAttribute('aria-checked', 'true');
    applyBrand(btn.dataset.primary, btn.dataset.secondary);
    btn.style.setProperty('--a', btn.dataset.primary);
    btn.style.setProperty('--b', btn.dataset.secondary);
  });
});

colorPrimaryEl.addEventListener('input', () => {
  applyBrand(colorPrimaryEl.value, selectedSecondary);
});
colorSecondaryEl.addEventListener('input', () => {
  applyBrand(selectedPrimary, colorSecondaryEl.value);
});

/* ═══════════════════════════════════════════════════════════════════════════
   Voice recording → Whisper STT
   ═══════════════════════════════════════════════════════════════════════════ */
recordBtn.addEventListener('click', async () => {
  if (isRecording) {
    stopRecording();
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    startRecording(stream);
  } catch (err) {
    setHelper(`⚠ Microphone access denied: ${err.message}`);
  }
});

function startRecording(stream) {
  audioChunks = [];
  mediaRecorder = new MediaRecorder(stream, { mimeType: 'audio/webm' });
  mediaRecorder.ondataavailable = e => { if (e.data.size > 0) audioChunks.push(e.data); };
  mediaRecorder.onstop = () => sendToWhisper(stream);
  mediaRecorder.start(200);
  isRecording = true;

  recordBtn.classList.add('recording');
  voiceBar.classList.add('recording');
  voiceStatus.textContent = 'Recording… click to stop';
  setHelper('🎙 Recording your voice prompt. Speak clearly, then click the mic again.');
}

function stopRecording() {
  if (mediaRecorder && mediaRecorder.state !== 'inactive') {
    mediaRecorder.stop();
  }
  isRecording = false;
  recordBtn.classList.remove('recording');
  voiceBar.classList.remove('recording');
  voiceBar.classList.add('transcribing');
  voiceStatus.textContent = 'Transcribing with Whisper…';
  setHelper('🔄 Sending audio to Whisper STT…');
}

async function sendToWhisper(stream) {
  stream.getTracks().forEach(t => t.stop());
  const blob = new Blob(audioChunks, { type: 'audio/webm' });
  const form = new FormData();
  form.append('audio', blob, 'recording.webm');

  try {
    const resp = await fetch(`${API_BASE}/transcribe`, { method: 'POST', body: form });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (data.text) {
      promptEl.value = data.text;
      voiceStatus.textContent = 'Transcription complete ✓';
      setHelper(`✅ Whisper transcribed: "${data.text.slice(0, 80)}…"`);
    } else {
      voiceStatus.textContent = 'Nothing detected';
      setHelper('⚠ Whisper returned empty. Is the model downloaded? (whisper.load_model("base"))');
    }
  } catch (err) {
    voiceStatus.textContent = 'Transcription failed';
    setHelper(`❌ Transcription error: ${err.message}. Check backend is running.`);
  } finally {
    voiceBar.classList.remove('transcribing');
    voiceStatus.textContent = voiceStatus.textContent || 'Ready to record';
  }
}

/* ═══════════════════════════════════════════════════════════════════════════
   Generate
   ═══════════════════════════════════════════════════════════════════════════ */
sampleBtn.addEventListener('click', () => {
  promptEl.value = 'Create a pitch deck for our new eco-friendly water bottle targeting national grocery and outdoor retailers. Emphasize margin, durability, sustainability certification, and launch support.';
  setHelper('Sample brief loaded. Click Generate to start the pipeline.');
});

generateBtn.addEventListener('click', startGeneration);

async function startGeneration() {
  const prompt = promptEl.value.trim();
  if (!prompt) {
    promptEl.focus();
    setHelper('⚠ Please enter a product brief or record a voice prompt first.');
    return;
  }

  // Reset UI
  clearDownloads();
  setOutputStatus('pptxStatus', 'queued');
  setOutputStatus('mp4Status', 'queued');
  setOutputStatus('svgStatus', 'queued');
  renderPipeline(0);
  generateBtn.disabled = true;
  projectBadge.textContent = '';

  try {
    const params = new URLSearchParams({
      prompt,
      primary_color:   selectedPrimary,
      secondary_color: selectedSecondary,
      company_name:    companyEl.value.trim() || 'AutoPitch Co.',
    });
    const resp = await fetch(`${API_BASE}/quick-generate?${params}`, { method: 'POST' });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${resp.status}`);
    }
    const data = await resp.json();
    currentProjectId = data.project_id;
    projectBadge.textContent = `ID: ${currentProjectId.slice(0, 8)}…`;
    setHelper(`✅ Queued! Project ${currentProjectId.slice(0,8)}… is now processing in the background.`);
    startPolling();
  } catch (err) {
    setHelper(`❌ Could not start generation: ${err.message}. Is the backend running on :8000?`);
    generateBtn.disabled = false;
    renderPipeline(-1);
  }
}

/* ═══════════════════════════════════════════════════════════════════════════
   Polling
   ═══════════════════════════════════════════════════════════════════════════ */
function startPolling() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(() => pollStatus(currentProjectId), POLL_INTERVAL);
}

function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  generateBtn.disabled = false;
}

async function pollStatus(projectId) {
  if (!projectId) return;
  try {
    const resp = await fetch(`${API_BASE}/projects/${projectId}/status`);
    if (!resp.ok) return;
    const data = await resp.json();
    handleStatusUpdate(data);
  } catch {
    // Network blip – continue polling
  }
}

function handleStatusUpdate(data) {
  const { status, assets, error_message } = data;
  const stepIdx = STATUS_TO_STEP[status] ?? 0;
  renderPipeline(stepIdx);

  // Update output cards based on available assets
  if (assets) {
    if (assets.pptx) {
      setOutputStatus('pptxStatus', 'ready');
      showDownload(pptxDownload, assets.pptx);
    }
    if (assets.mp4) {
      setOutputStatus('mp4Status', 'ready');
      showDownload(mp4Download, assets.mp4);
    }
    if (assets.svg) {
      setOutputStatus('svgStatus', 'ready');
      showDownload(svgDownload, assets.svg);
    }
  }

  // Special statuses
  if (status === 'deck_ready') {
    setHelper('🎉 Deck is ready! Video is still rendering in the background…');
  }
  if (status === 'video_rendering') {
    setHelper('🎬 ComfyUI is rendering scene clips… Video will be ready soon.');
  }
  if (status === 'completed') {
    setHelper('✅ All assets generated! Download your PPTX deck and promo video below.');
    renderPipeline(PIPELINE_STEPS.length); // all done
    progressFill.style.width = '100%';
    stopPolling();
  }
  if (status === 'failed') {
    setHelper(`❌ Generation failed: ${error_message || 'Unknown error'}. Check backend logs.`);
    renderPipeline(-1);
    stopPolling();
  }
}

/* ═══════════════════════════════════════════════════════════════════════════
   UI helpers
   ═══════════════════════════════════════════════════════════════════════════ */
function setHelper(msg) {
  helperEl.textContent = msg;
}

function setOutputStatus(elemId, status) {
  const el = $(elemId);
  if (!el) return;
  el.textContent = status;
  el.className = 'out-status';
  if (status === 'ready')     el.classList.add('ready');
  if (status === 'rendering') el.classList.add('rendering');
}

function showDownload(anchorEl, url) {
  if (!anchorEl || !url) return;
  anchorEl.href = url;
  anchorEl.classList.remove('hidden');
}

function clearDownloads() {
  [pptxDownload, mp4Download, svgDownload].forEach(a => {
    a.classList.add('hidden');
    a.href = '#';
  });
}

/* ═══════════════════════════════════════════════════════════════════════════
   Backend health check
   ═══════════════════════════════════════════════════════════════════════════ */
async function checkApiHealth() {
  try {
    const resp = await fetch('/health', { signal: AbortSignal.timeout(3000) });
    if (resp.ok) {
      const data = await resp.json();
      apiStatusEl.className = 'api-dot online';
      apiLabelEl.textContent = `API v${data.version || '1.0'} ✓`;
    } else {
      throw new Error('non-ok');
    }
  } catch {
    apiStatusEl.className = 'api-dot offline';
    apiLabelEl.textContent = 'Backend offline';
  }
}

/* ── Init ─────────────────────────────────────────────────────────────────── */
renderPipeline(-1);
checkApiHealth();
setInterval(checkApiHealth, 15000); // re-check every 15s
