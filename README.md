<div align="center">

<img src="assets/icon.png" width="72" alt="Meeting Scribe Icon" />

# Meeting Scribe

**Privacy-first, 100% local desktop app for transcribing classes, lectures, and meetings into structured study notes.**

[![Python](https://img.shields.io/badge/Python-3.11+-111111?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![ASR](https://img.shields.io/badge/ASR-faster--whisper-111111?style=flat-square)](https://github.com/SYSTRAN/faster-whisper)
[![LLM](https://img.shields.io/badge/LLM-Ollama-111111?style=flat-square)](https://ollama.com/)
[![uv](https://img.shields.io/badge/Package-uv-111111?style=flat-square)](https://docs.astral.sh/uv/)
[![CI](https://img.shields.io/github/actions/workflow/status/cunhanina/meeting_scribe/ci.yml?style=flat-square&label=Tests)](https://github.com/cunhanina/meeting_scribe/actions)
[![Platform](https://img.shields.io/badge/macOS-ScreenCaptureKit-111111?style=flat-square&logo=apple&logoColor=white)](#macos-system-audio-setup)

</div>

---

## Overview

Cloud transcription tools compromise privacy, lock features behind subscriptions, and require fragile virtual audio cables on macOS just to record a lecture without microphone bleed.

**Meeting Scribe** solves this with a minimal, monochrome desktop application that runs **100% locally**:

1. **Captures pure computer audio, single apps, or individual windows/tabs** on macOS via `ScreenCaptureKit` and on Windows via native `WASAPI Loopback` (zero microphone bleed, no virtual cables required)—or records microphone / dual-channel audio.
2. **Transcribes live in real time** while recording using `faster-whisper` (CTranslate2) with automatic Apple Silicon `MPS` / NVIDIA `CUDA` acceleration and forgiving VAD.
3. **Synthesizes structured notes** using local **Ollama** models—turning 1–2 hour classes into study-ready Markdown without a single byte leaving your machine.

---

## Quick Start

### 1. Prerequisites
- **Python 3.11+**
- **[Ollama](https://ollama.com/)** with at least one local model pulled:
  ```bash
  ollama pull llama3.2
  ```
- **macOS:** Xcode Command Line Tools (`xcode-select --install`) for native system/app/window audio capture.
- **Windows:** Built-in .NET Framework (`csc.exe`, pre-installed on Windows 10/11) for native WASAPI loopback capture.

### 2. One-Command Install
```bash
git clone https://github.com/cunhanina/meeting_scribe.git
cd meeting_scribe

# macOS / Linux:
chmod +x setup.sh && ./setup.sh

# Windows (Command Prompt / PowerShell):
setup.bat
```

The setup script automatically installs `uv` (if needed), syncs Python dependencies, compiles the native system audio helper (`ScreenCaptureKit` on macOS, `WASAPI` on Windows), and on macOS builds a double-clickable **`dist/Meeting Scribe.app`**.

### 3. Launch
```bash
# macOS (double-click or drag to /Applications)
open "dist/Meeting Scribe.app"

# Or run from terminal (macOS / Windows / Linux)
uv run main.py
```

---

## Features

| Feature | Details |
| :--- | :--- |
| **App, Tab/Window & System Audio** | Native `ScreenCaptureKit` helper on macOS (`MeetingScribeAudioTap.app`) can isolate a **single app** (e.g., `App: Safari`) or **single window/tab** (`Tab/Window: Safari — ...`), or capture full system audio. On Windows, native `WASAPI Loopback` (`windows_audio_tap.exe`) and virtual loopback cables (`Stereo Mix`, `VB-Cable`, `Voicemeeter`) are supported out of the box. |
| **Real-Time Live Transcription** | Streams transcript segments live to the screen as audio is recorded, with Apple Silicon `MPS` and NVIDIA `CUDA` hardware acceleration and offline-first local model caching. |
| **Class & Meeting AI Modes** | **Lecture Notes** (Overview, Core Concepts, Detailed Notes, Formulas/Examples, Deadlines, Review Questions), **Study Flashcards** (Q&A + Glossary + Exam Topics), **Meeting Summary** (Executive Summary + Action Items table), and **Translate**. |
| **Long-Lecture Map-Reduce** | Automatically chunks transcripts over 12,000 characters and synthesizes them sequentially so 1–2 hour classes never get silently truncated by local LLM context limits. |
| **Bilingual & Auto-Detect** | Supports `Auto → EN`, `Auto → PT-BR`, `English`, and `Português (BR)`. |
| **Non-Blocking Workflow** | Pause/Resume during breaks, load existing `.wav`/`.mp3`/`.m4a`/`.mp4` files, edit transcripts inline, cancel long jobs, and copy or export clean `.md` files. |
| **Session History & Prefs** | Auto-saves sessions to `~/.meeting_scribe/sessions/` and remembers your preferred models, language, and audio source. |
| **Minimalist Monochrome UI** | Built with `customtkinter`, `JetBrains Mono` / `SF Mono` typography, styled Markdown headings, live word/segment stats, and a real-time VU meter. |

---

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `⌘R` / `Ctrl+R` | Start / Stop recording |
| `⌘P` / `Ctrl+P` | Pause / Resume recording |
| `⌘O` / `Ctrl+O` | Load existing audio or video file |
| `⌘S` / `Ctrl+S` | Export notes & transcript to `.md` |

---

## Architecture

```mermaid
flowchart LR
    A["Audio Source\n(ScreenCaptureKit / Mic / Both)"] -->|16 kHz Mono PCM| B["AudioRecorder\n(Resample + Mixer + WAV)"]
    C["Existing File\n(.mp3 / .m4a / .mp4 / .wav)"] --> D["Transcriber\n(faster-whisper + VAD)"]
    B --> D
    D -->|Segments + Timestamps| E["GUI Event Queue\n(50ms Main-Thread Poll)"]
    E --> F["Summarizer\n(Ollama Streaming + Map-Reduce)"]
    F -->|Styled Markdown| G["Exporter / Session History\n(.md & ~/.meeting_scribe)"]
```

### Project Structure
```text
meeting_scribe/
├── main.py                      # Application entry point
├── audio/
│   ├── recorder.py              # Sounddevice, scipy 16kHz resampling, mixer, pause/resume
│   └── macos_audio_tap.swift    # Native macOS ScreenCaptureKit pure system-audio tap
├── ai/
│   ├── transcriber.py           # faster-whisper wrapper with cancellation support
│   └── summarizer.py            # Ollama streaming client + map-reduce for long lectures
├── ui/
│   └── app_window.py            # Monochrome CustomTkinter GUI, history modal, shortcuts
├── utils/
│   ├── exporter.py              # Markdown builder & file exporter
│   └── settings.py              # Persistent preferences & session auto-save
├── scripts/
│   └── build_macos_app.sh       # Packages dist/Meeting Scribe.app with icon.icns
├── tests/                       # Pytest unit test suite
└── setup.sh                     # One-command setup & build script
```

---

## macOS System Audio Setup

On the first **System Audio** recording, macOS requires **Screen & System Audio Recording** permission:

1. Open **System Settings → Privacy & Security → Screen & System Audio Recording**.
2. Toggle **ON** the app you launched Meeting Scribe from (**Terminal**, **iTerm**, **VS Code**, or **Meeting Scribe.app**).
3. Click **`+`** and add `audio/bin/MeetingScribeAudioTap.app` if prompted (Meeting Scribe can reveal it in Finder automatically).

---

## Development & Testing

```bash
# Run unit tests
make test       # or: uv run pytest -v

# Build macOS .app bundle
make app        # or: ./scripts/build_macos_app.sh

# Clean generated artifacts
make clean
```

---

<div align="center">

### Built by [Nina Cunha](https://github.com/cunhanina)

**Data Science · Industrial Automation · Software Engineering**

[![LinkedIn](https://img.shields.io/badge/LinkedIn-0A66C2?style=flat-square&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/nscunha/)
[![GitHub](https://img.shields.io/badge/GitHub-181717?style=flat-square&logo=github&logoColor=white)](https://github.com/cunhanina)

</div>
