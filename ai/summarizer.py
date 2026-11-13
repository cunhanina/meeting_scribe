"""
ai/summarizer.py
----------------
Interfaces with the local Ollama REST API.
Supports class/lecture notetaking modes, study flashcards, meeting summaries,
and translation — with automatic chunked map-reduce for long transcripts.
"""

import json
import threading
from typing import Callable, Generator, Optional

import requests

OLLAMA_BASE_URL = "http://localhost:11434"
MAX_DIRECT_CHARS = 12_000
CHUNK_SIZE_CHARS = 10_000

LECTURE_PROMPT_EN = """You are an expert academic note-taker. Your task is to transform a class or lecture transcription into clear, comprehensive, study-ready Markdown notes.

Always respond in this exact Markdown format:

## 📚 Lecture Overview
[2-4 sentence summary of the main subject and learning objectives]

## 🧠 Core Concepts & Definitions
- **[Term / Concept]:** [Clear, accurate definition or explanation]

## 📝 Detailed Notes
### [Topic / Section 1]
- [Key point, explanation, or mechanism]
- [Supporting detail or example mentioned]

## 📐 Formulas, Examples & Key Takeaways
- [Important formula, code pattern, case study, or takeaway]

## 📅 Assignments, Deadlines & Reminders
- [Any homework, exam dates, readings, or "None mentioned"]

## ❓ Review Questions
1. [Question to test understanding of the material]
2. [Question to test understanding of the material]
"""

LECTURE_PROMPT_PT = """Você é um especialista em anotações acadêmicas. Sua tarefa é transformar a transcrição de uma aula em notas de estudo claras, completas e organizadas em Markdown.

Sempre responda neste formato exato em Markdown:

## 📚 Visão Geral da Aula
[Resumo de 2-4 frases sobre o tema principal e os objetivos da aula]

## 🧠 Conceitos e Definições Principais
- **[Termo / Conceito]:** [Definição ou explicação clara e precisa]

## 📝 Notas Detalhadas
### [Tópico / Seção 1]
- [Ponto-chave, explicação ou mecanismo]
- [Detalhe de apoio ou exemplo citado]

## 📐 Fórmulas, Exemplos e Pontos-Chave
- [Fórmula importante, exemplo prático, estudo de caso ou conclusão]

## 📅 Atividades, Prazos e Avisos
- [Trabalhos, datas de prova, leituras indicadas ou "Nenhum mencionado"]

## ❓ Questões de Revisão
1. [Pergunta para testar o entendimento do conteúdo]
2. [Pergunta para testar o entendimento do conteúdo]
"""

FLASHCARDS_PROMPT_EN = """You are an expert tutor creating active-recall study materials from a class transcription.

Always respond in this exact Markdown format:

## 🃏 Study Flashcards
**Q1:** [Clear question about a key concept]
**A1:** [Concise, accurate answer]

**Q2:** [Clear question]
**A2:** [Concise answer]

## 📖 Key Glossary
| Term | Meaning |
|------|---------|
| [Term] | [Brief definition] |

## 🎯 Likely Exam Topics
- [High-yield topic emphasized in the lecture]
"""

FLASHCARDS_PROMPT_PT = """Você é um tutor especialista criando material de estudo com recordação ativa a partir da transcrição de uma aula.

Sempre responda neste formato exato em Markdown:

## 🃏 Flashcards de Estudo
**P1:** [Pergunta clara sobre um conceito-chave]
**R1:** [Resposta concisa e precisa]

**P2:** [Pergunta clara]
**R2:** [Resposta concisa]

## 📖 Glossário Principal
| Termo | Significado |
|-------|-------------|
| [Termo] | [Definição breve] |

## 🎯 Prováveis Tópicos de Prova
- [Tópico de alta relevância enfatizado na aula]
"""

MEETING_PROMPT_EN = """You are an expert meeting analyst. Your task is to analyze meeting transcriptions and produce structured summaries.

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

MEETING_PROMPT_PT = """Você é um analista especialista em reuniões. Sua tarefa é analisar transcrições de reuniões e produzir resumos estruturados.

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

TRANSLATE_PROMPT_EN = (
    "Translate the following transcription to English. Preserve timestamps and speaker labels if present. "
    "Output only the translation, no explanations.\n\nTranscription:\n"
)
TRANSLATE_PROMPT_PT = (
    "Traduza a seguinte transcrição para Português Brasileiro. Preserve os timestamps e rótulos de palestrantes, "
    "se presentes. Retorne apenas a tradução, sem explicações.\n\nTranscrição:\n"
)


def split_transcript_chunks(text: str, max_chars: int = CHUNK_SIZE_CHARS) -> list[str]:
    """Split a long transcript on line boundaries into chunks <= max_chars."""
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in text.splitlines(keepends=True):
        if current_len + len(line) > max_chars and current_lines:
            chunks.append("".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += len(line)

    if current_lines:
        chunks.append("".join(current_lines))
    return chunks


def _get_prompts(language: str, mode: str) -> tuple[str, str]:
    is_pt = language == "pt-BR"

    if mode == "translate":
        return "", TRANSLATE_PROMPT_PT if is_pt else TRANSLATE_PROMPT_EN

    if mode == "lecture_notes":
        system = LECTURE_PROMPT_PT if is_pt else LECTURE_PROMPT_EN
        preamble = (
            "Crie notas de estudo estruturadas a partir da seguinte transcrição de aula:\n\n"
            if is_pt
            else "Create structured study notes from the following class transcription:\n\n"
        )
        return system, preamble

    if mode == "study_flashcards":
        system = FLASHCARDS_PROMPT_PT if is_pt else FLASHCARDS_PROMPT_EN
        preamble = (
            "Crie flashcards e guia de revisão a partir da seguinte transcrição de aula:\n\n"
            if is_pt
            else "Create study flashcards and a review guide from the following class transcription:\n\n"
        )
        return system, preamble

    # Default: meeting_summary (also accepts legacy "summarize")
    system = MEETING_PROMPT_PT if is_pt else MEETING_PROMPT_EN
    preamble = (
        "Analise e resuma a seguinte transcrição:\n\n"
        if is_pt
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

    def generate_stream(
        self,
        model: str,
        prompt: str,
        system: str = "",
        num_ctx: int = 8192,
    ) -> Generator[str, None, None]:
        payload: dict = {
            "model": model,
            "prompt": prompt,
            "stream": True,
            "options": {"num_ctx": num_ctx},
        }
        if system:
            payload["system"] = system

        try:
            with self._session.post(
                f"{self._base_url}/api/generate",
                json=payload,
                stream=True,
                timeout=(10, 300),
            ) as resp:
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
            raise RuntimeError("Ollama is not running. Start it with: ollama serve") from exc
        except requests.exceptions.Timeout as exc:
            raise RuntimeError("Connection to Ollama timed out.") from exc


class Summarizer:
    def __init__(self, client: OllamaClient, language: str = "en"):
        self._client = client
        self._language = language
        self._active_thread: Optional[threading.Thread] = None
        self._cancel_flag = threading.Event()

    def process_async(
        self,
        transcription: str,
        model: str,
        mode: str,
        on_token: Callable[[str], None],
        on_done: Callable[[str], None],
        on_error: Callable[[str], None],
        on_status: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.cancel()
        self._cancel_flag.clear()
        thread = threading.Thread(
            target=self._worker,
            args=(transcription, model, mode, on_token, on_done, on_error, on_status),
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

    def _collect_generation(self, model: str, prompt: str, system: str) -> str:
        tokens: list[str] = []
        for token in self._client.generate_stream(model, prompt, system):
            if self._cancel_flag.is_set():
                return ""
            tokens.append(token)
        return "".join(tokens)

    def _worker(
        self,
        transcription: str,
        model: str,
        mode: str,
        on_token: Callable[[str], None],
        on_done: Callable[[str], None],
        on_error: Callable[[str], None],
        on_status: Optional[Callable[[str], None]] = None,
    ) -> None:
        cb_status = on_status or (lambda _: None)
        try:
            system_prompt, preamble = _get_prompts(self._language, mode)
            chunks = split_transcript_chunks(transcription, MAX_DIRECT_CHARS)

            if len(chunks) == 1:
                prompt = preamble + transcription
                full_text: list[str] = []
                for token in self._client.generate_stream(model, prompt, system_prompt):
                    if self._cancel_flag.is_set():
                        return
                    on_token(token)
                    full_text.append(token)
                on_done("".join(full_text))
                return

            # Map-reduce for long classes/meetings
            if mode == "translate":
                full_translated: list[str] = []
                for idx, chunk in enumerate(chunks, start=1):
                    if self._cancel_flag.is_set():
                        return
                    cb_status(f"Translating part {idx}/{len(chunks)}...")
                    for token in self._client.generate_stream(model, preamble + chunk, system_prompt):
                        if self._cancel_flag.is_set():
                            return
                        on_token(token)
                        full_translated.append(token)
                    on_token("\n\n")
                    full_translated.append("\n\n")
                on_done("".join(full_translated).strip())
                return

            is_pt = self._language == "pt-BR"
            part_notes: list[str] = []
            extract_sys = (
                "Extraia os principais conceitos, definições, exemplos, prazos e pontos-chave desta parte da transcrição em tópicos concisos."
                if is_pt
                else "Extract all key concepts, definitions, examples, deadlines, and takeaways from this part of the transcript as concise bullet points."
            )

            for idx, chunk in enumerate(chunks, start=1):
                if self._cancel_flag.is_set():
                    return
                cb_status(f"Analyzing part {idx}/{len(chunks)}...")
                summary_part = self._collect_generation(model, chunk, extract_sys)
                if self._cancel_flag.is_set():
                    return
                part_notes.append(f"### Part {idx}\n{summary_part}")

            cb_status("Synthesizing final notes...")
            combined_prompt = (
                preamble
                + "Below are detailed notes extracted sequentially from each part of the full recording:\n\n"
                + "\n\n".join(part_notes)
            )
            final_text: list[str] = []
            for token in self._client.generate_stream(model, combined_prompt, system_prompt):
                if self._cancel_flag.is_set():
                    return
                on_token(token)
                final_text.append(token)
            on_done("".join(final_text))

        except RuntimeError as exc:
            on_error(str(exc))
        except Exception as exc:
            on_error(f"Unexpected error: {exc}")
