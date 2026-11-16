from ai.transcriber import TranscriptionSegment
from utils.exporter import build_markdown, export_to_file, sanitize_filename


def test_sanitize_filename():
    assert sanitize_filename("CS101 - Lecture 5 (Graphs)") == "CS101 - Lecture 5 (Graphs)"
    assert sanitize_filename('Bad/Name:With*Chars?"<>|') == "BadNameWithChars"


def test_build_markdown_with_title_and_override():
    segs = [TranscriptionSegment(start=0.0, end=125.0, text="Intro to graphs")]
    md = build_markdown(
        segments=segs,
        summary="## Lecture Overview\nGraphs basics.",
        device_name="macOS System Audio (Native)",
        whisper_model="small",
        ollama_model="llama3.2",
        language="en",
        title="CS101 - Lecture 5",
        mode="Lecture Notes",
        transcript_override="**[00:00]** Edited intro to graphs",
    )
    assert "# 🎙️ CS101 - Lecture 5" in md
    assert "| Duration | 02:05 |" in md
    assert "| Mode | Lecture Notes |" in md
    assert "Edited intro to graphs" in md


def test_export_to_file(tmp_path):
    out_file = tmp_path / "CS101 - Lecture 5.md"
    segs = [TranscriptionSegment(start=10.0, end=20.0, text="Test segment")]
    path = export_to_file(
        segments=segs,
        summary="Summary text",
        output_path=str(out_file),
        language="pt-BR",
    )
    assert path == str(out_file)
    content = out_file.read_text(encoding="utf-8")
    assert "## ℹ️ Metadados" in content
    assert "Test segment" in content
