# 🎙️ Meeting Scribe

![Python](https://img.shields.io/badge/Python-3.11+-blue.svg?logo=python&logoColor=white)
![AI ASR](https://img.shields.io/badge/ASR-faster--whisper-yellow)
![LLM](https://img.shields.io/badge/LLM-Ollama-black)
![Environment](https://img.shields.io/badge/Env-macOS_%7C_Windows_%7C_Linux-green)
![Package Manager](https://img.shields.io/badge/Package-uv-purple)

A privacy-first, 100% local desktop application for meeting transcription and summarization. Built with a brutalist, minimalist monochrome GUI, it combines raw audio engineering with state-of-the-art local AI models.

**The Problem:** Modern corporate environments require accurate meeting minutes and summaries. However, cloud-based transcription tools compromise data privacy, require expensive subscriptions, and fail to provide customizable, locally-processed outputs.

**The Solution:** A standalone application that bridges raw audio capture with local AI inference. This repository provides a multi-threaded architecture capable of capturing system and microphone audio simultaneously, transcribing it via Whisper, and generating structured executive summaries using local Ollama models—all without a single byte of data leaving your machine.

---

## 📸 Capabilities
* **Dual-Channel Audio Mixing:** Captures both physical microphone and virtual system audio simultaneously, using non-blocking queues and thread-safe Numpy arrays to prevent timeline dropouts.
* **Aggressive ASR Tuning:** Custom-tuned `faster-whisper` integration that bypasses standard Voice Activity Detection (VAD) fail-safes to ensure 100% transcription capture even in noisy or overlapping meeting environments.
* **Asynchronous AI Summarization:** Interfaces with the local Ollama REST API to stream token-by-token contextual summaries and action items in both English and Brazilian Portuguese.
* **Modern Geometric GUI:** A bespoke, stark monochrome graphical interface built on `customtkinter`, featuring real-time VU meters, seamless tab switching, and dynamic loading overlays.
* **Markdown Export:** Automated generation of `.md` files containing detailed metadata, the executive summary, and the full timestamped transcription.

## 🛠 Tech Stack
| Component | Technology | Description |
| :--- | :--- | :--- |
| **Frontend** | CustomTkinter | Python UI library used for the stark monochrome aesthetic |
| **Audio Processing** | Sounddevice & Numpy | Real-time audio capture, channel mixing, and RMS level calculation |
| **Transcription** | faster-whisper | CTranslate2-based implementation of OpenAI's Whisper model |
| **Summarization** | Ollama | Local LLM runner for executing Llama/Mistral/Gemma models |
| **Dependency Management** | uv | Extremely fast Python package and environment manager |

## 🧠 System Architecture
This application is structured around a decoupled, thread-safe architecture:
1.  **UI & Event Queue (Main Thread):** The graphical interface runs on the main thread, polling a standard `queue.Queue` at 50ms intervals to receive non-blocking updates (VU levels, transcription text, AI tokens) from background workers.
2.  **Audio Layer (Background Threads):** Audio streams operate on dedicated daemon threads, safely mixing 16kHz mono audio channels before dumping them to a local `.wav` artifact.
3.  **AI Inference (Background Threads):** Heavy computational tasks (model loading, Whisper transcription, and Ollama HTTP requests) are isolated in worker threads to prevent GUI freezing and ensure responsive user interaction.

## 🚀 Getting Started

### Prerequisites
* **Python 3.11+**
* **[uv](https://docs.astral.sh/uv/)** installed on your system.
* **[Ollama](https://ollama.com/)** installed and running locally.

### Installation
1. Clone the repository:
   ```bash
   git clone https://github.com/maxykoin/meeting_scribe.git
   cd meeting_scribe
   ```
2. Sync the dependencies and virtual environment using `uv`:
   ```bash
   uv sync
   ```
3. Run the application:
   ```bash
   uv run main.py
   ```

---

<div align="center">

### Built with ❤️ by [Nina Cunha](https://github.com/maxykoin)

**Data Science · Industrial Automation · Software Engineering**

[![LinkedIn](https://img.shields.io/badge/Connect-LinkedIn-blue?style=for-the-badge&logo=linkedin)](https://www.linkedin.com/in/nscunha/)
[![GitHub](https://img.shields.io/badge/Follow-GitHub-181717?style=for-the-badge&logo=github)](https://github.com/maxykoin)

</div>