"""
ai/summarizer.py
----------------
Interfaces with the local Ollama REST API.
"""

import json
import threading
from typing import Callable, Generator, Optional

import requests

OLLAMA_BASE_URL = "http://localhost:11434"

SYSTEM_PROMPT_EN = """You are an expert meeting analyst. Your task is to analyze meeting transcriptions and produce structured summaries.

Always respond in this exact Markdown format:

## 📋 Executive Summary
[2-4 sentence overview of what was discussed]

## 🎯 Key Topics
- [Topic 1]
- [Topic 2]
- [Topic 3]

## ✅ Action Items
| Task | Owner | Deadline |
|------|-------|----------|
| [action] | [person or TBD] | [date or TBD] |

## 💡 Key Decisions
- [Decision 1]
- [Decision 2]

## 📌 Next Steps
- [Next step 1]
- [Next step 2]
"""

SYSTEM_PROMPT_PT = """Você é um analista especialista em reuniões. Sua tarefa é analisar transcrições de reuniões e produzir resumos estruturados.

Sempre responda neste formato exato em Markdown:

## 📋 Resumo Executivo
[Visão geral de 2-4 frases sobre o que foi discutido]

## 🎯 Tópicos Principais
- [Tópico 1]
- [Tópico 2]
- [Tópico 3]

## ✅ Itens de Ação
| Tarefa | Responsável | Prazo |
|--------|-------------|-------|
| [ação] | [pessoa ou A definir] | [data ou A definir] |

## 💡 Decisões Tomadas
- [Decisão 1]
- [Decisão 2]

## 📌 Próximos Passos
- [Próximo passo 1]
- [Próximo passo 2]
"""

TRANSLATE_PROMPT_EN = """Translate the following meeting transcription to English. Preserve timestamps and speaker labels if present. Output only the translation, no explanations.\n\nTranscription:\n"""
TRANSLATE_PROMPT_PT = """Traduza a seguinte transcrição de reunião para Português Brasileiro. Preserve os timestamps e rótulos de palestrantes, se presentes. Retorne apenas a tradução, sem explicações.\n\nTranscrição:\n"""

def _get_system_prompt(language: str, mode: str) -> tuple[str, str]:
    if mode == "translate":
        if language == "pt-BR":
            return "", TRANSLATE_PROMPT_PT
        return "", TRANSLATE_PROMPT_EN
    else:
        system = SYSTEM_PROMPT_PT if language == "pt-BR" else SYSTEM_PROMPT_EN
        preamble = (
            "Analise e resuma a seguinte transcrição:\n\n"
            if language == "pt-BR"
            else "Analyze and summarize the following transcription:\n\n"
        )
        return system, preamble

class OllamaClient:
    def __init__(self, base_url: str = OLLAMA_BASE_URL):
        self._base_url = base_url.rstrip("/")
        self._session = requests.Session()

    def list_models(self) -> list[str]:
        try:
            resp = self._session.get(f"{self._base_url}/api/tags", timeout=5)
            resp.raise_for_status()
            data = resp.json()
            return [m["name"] for m in data.get("models", [])]
        except Exception:
            return []

    def is_available(self) -> bool:
        try:
            resp = self._session.get(f"{self._base_url}/api/tags", timeout=3)
            return resp.status_code == 200
        except Exception:
            return False

    def generate_stream(self, model: str, prompt: str, system: str = "") -> Generator[str, None, None]:
        payload: dict = {"model": model, "prompt": prompt, "stream": True}
        if system:
            payload["system"] = system

        try:
            with self._session.post(f"{self._base_url}/api/generate", json=payload, stream=True, timeout=(10, 300)) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if line:
                        try:
                            data = json.loads(line)
                            token = data.get("response", "")
                            if token:
                                yield token
                            if data.get("done"):
                                return
                        except json.JSONDecodeError:
                            continue
        except requests.exceptions.ConnectionError as exc:
            raise RuntimeError("Ollama não está rodando. Inicie com: ollama serve") from exc
        except requests.exceptions.Timeout as exc:
            raise RuntimeError("Timeout na conexão com Ollama.") from exc

class Summarizer:
    def __init__(self, client: OllamaClient, language: str = "en"):
        self._client = client
        self._language = language
        self._active_thread: Optional[threading.Thread] = None
        self._cancel_flag = threading.Event()

    def process_async(
        self, transcription: str, model: str, mode: str,
        on_token: Callable[[str], None], on_done: Callable[[str], None], on_error: Callable[[str], None]
    ) -> None:
        self.cancel()
        self._cancel_flag.clear()
        thread = threading.Thread(
            target=self._worker,
            args=(transcription, model, mode, on_token, on_done, on_error),
            daemon=True,
        )
        self._active_thread = thread
        thread.start()

    def cancel(self) -> None:
        self._cancel_flag.set()
        if self._active_thread and self._active_thread.is_alive():
            self._active_thread.join(timeout=2)

    def set_language(self, language: str) -> None:
        self._language = language

    def _worker(self, transcription: str, model: str, mode: str, on_token: Callable[[str], None], on_done: Callable[[str], None], on_error: Callable[[str], None]) -> None:
        try:
            system_prompt, preamble = _get_system_prompt(self._language, mode)
            prompt = preamble + transcription

            full_text = []
            for token in self._client.generate_stream(model, prompt, system_prompt):
                if self._cancel_flag.is_set():
                    return
                on_token(token)
                full_text.append(token)

            on_done("".join(full_text))
        except RuntimeError as exc:
            on_error(str(exc))
        except Exception as exc:
            on_error(f"Erro inesperado: {exc}")