<div align="center">
  <img src="https://img.shields.io/badge/Status-Active%20Development-brightgreen" alt="Status" />
  <img src="https://img.shields.io/badge/License-MIT-blue" alt="License" />
  <img src="https://img.shields.io/badge/Stack-Python%20%7C%20FastAPI%20%7C%20Node.js-black" alt="Stack" />
</div>

<h1 align="center">🚀 AutoPitch Studio</h1>
<p align="center"><strong>Turn your voice into a fully editable, branded Microsoft PowerPoint Pitch Deck in 10 seconds.</strong></p>

<p align="center">
  <em>Say goodbye to $30/mo SaaS subscriptions and locked-in PDFs. AutoPitch Studio is a 100% free, privacy-first, open-source pipeline that runs on your local machine.</em>
</p>

<hr>

## 💡 The Problem it Solves
Founders, marketers, and sales teams often brainstorm out loud. Turning those 30-second brilliant ideas into a structured, formatted 10-slide pitch deck traditionally takes **hours of manual formatting** or relies on **expensive SaaS tools** (like Tome or Gamma) that harvest your private data and lock you into their web editors.

## 🎯 The Solution
**AutoPitch Studio** is a "Frictionless Brainstorming" machine. 
1. 🎙️ **Speak your idea** into the microphone.
2. 🧠 **Local AI** instantly transcribes and structures your business model.
3. 📊 **Native Export** automatically generates a *fully editable* `.pptx` file based on your brand colors.

You own the file. You own the data. It costs $0 per month.

---

## ✨ Features
* **Zero Cost**: Built entirely on free, open-source models and APIs. No credit cards required.
* **True Native PPTX**: We don't export un-editable PDFs. You get a real Microsoft PowerPoint file with editable text boxes, shapes, and layouts.
* **Privacy-First**: Uses local Whisper AI for speech-to-text. Your raw voice recordings never leave your machine.
* **Modular AI Architecture**: Choose between running **Llama 3 locally via Ollama** (100% offline) or using the **Groq Cloud API** for lightning-fast cloud generation.
* **Future-Proof Video Engine**: The foundation is built for cinematic video. While currently using a graceful placeholder engine, the architecture easily plugs into ComfyUI or Runway for deep-fake scene generation.

---

## 🛠️ Quick Start (Windows)

We've made installation a one-click process. No Docker required.

1. **Clone the repository:**
   ```bash
   git clone https://github.com/YOUR-USERNAME/autopitch-studio.git
   cd autopitch-studio
   ```

2. **Run the startup script:**
   ```powershell
   .\start-dev.ps1
   ```
   *This script automatically installs all dependencies, downloads the local AI models, and boots up the API and UI servers.*

3. **Open the App:**
   Go to **http://127.0.0.1:3000** in your browser.

---

## ⚙️ Configuration (The `.env` file)

AutoPitch Studio is highly customizable. Copy `env.example` to `.env` and configure your AI engine:

### Option A: Lightning Fast Cloud (Groq)
```env
LLM_PROVIDER=groq
GROQ_API_KEY=gsk_your_free_api_key_here
```

### Option B: 100% Offline Local (Ollama)
```env
LLM_PROVIDER=ollama
# Ensure Ollama is installed and run `ollama pull llama3`
```

---

## 🏗️ Architecture Stack
* **Frontend UI**: Vanilla JS / HTML5 Canvas (Glassmorphism design)
* **Backend Orchestrator**: Python FastAPI
* **Background Tasks**: Celery + Redis
* **Speech-to-Text**: Local OpenAI Whisper (`base` model)
* **Deck Compiler**: Node.js + PptxGenJS microservice
* **Video/Audio**: pyttsx3 (TTS) + FFmpeg

---

## 🤝 Contributing
This project is open-source and built for the community. If you want to integrate a new video provider (like Luma or ComfyUI), submit a Pull Request!

<p align="center">Built with ❤️ for founders who want to move fast.</p>
