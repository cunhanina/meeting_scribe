from ai.summarizer import (
    OllamaClient,
    Summarizer,
    _get_prompts,
    split_transcript_chunks,
)


def test_split_transcript_chunks():
    short = "Line 1\nLine 2\n"
    assert split_transcript_chunks(short, max_chars=100) == [short]

    lines = "".join(f"[00:{i:02d}] This is line number {i}.\n" for i in range(50))
    chunks = split_transcript_chunks(lines, max_chars=200)
    assert len(chunks) > 1
    assert all(len(c) <= 200 for c in chunks)
    assert "".join(chunks) == lines


def test_get_prompts_modes():
    sys_en, pre_en = _get_prompts("en", "lecture_notes")
    assert "Lecture Overview" in sys_en
    assert "class transcription" in pre_en

    sys_pt, pre_pt = _get_prompts("pt-BR", "study_flashcards")
    assert "Flashcards de Estudo" in sys_pt
    assert "flashcards" in pre_pt.lower()

    sys_tr, pre_tr = _get_prompts("en", "translate")
    assert sys_tr == ""
    assert "Translate" in pre_tr


def test_summarizer_chunked_map_reduce(monkeypatch):
    client = OllamaClient()
    calls = []

    def fake_stream(model, prompt, system="", num_ctx=8192):
        calls.append((model, system, len(prompt)))
        yield "Part summary."

    monkeypatch.setattr(client, "generate_stream", fake_stream)
    summarizer = Summarizer(client, language="en")

    # Force > MAX_DIRECT_CHARS to trigger map-reduce
    long_text = ("This is a long lecture sentence.\n" * 600)
    tokens = []
    done_text = []

    summarizer._worker(
        transcription=long_text,
        model="llama3",
        mode="lecture_notes",
        on_token=tokens.append,
        on_done=done_text.append,
        on_error=lambda e: (_ for _ in ()).throw(AssertionError(e)),
    )

    assert len(calls) >= 3  # at least 2 map calls + 1 reduce call
    assert done_text == ["Part summary."]
