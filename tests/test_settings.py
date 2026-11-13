from utils import settings


def test_config_and_session_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "_app_data_dir", lambda: str(tmp_path))

    cfg = settings.load_config()
    assert cfg["ai_mode"] == "Lecture Notes"

    settings.save_config({"whisper_model": "medium", "language": "English"})
    cfg2 = settings.load_config()
    assert cfg2["whisper_model"] == "medium"
    assert cfg2["language"] == "English"

    spath = settings.save_session(
        title="Algorithms Lecture 1",
        transcript="**[00:00]** Big O notation",
        summary="## Lecture Overview\nAsymptotic analysis.",
        mode="Lecture Notes",
        language="English",
    )
    assert spath is not None

    items = settings.list_sessions()
    assert len(items) == 1
    assert items[0]["title"] == "Algorithms Lecture 1"

    loaded = settings.load_session(items[0]["path"])
    assert loaded is not None
    assert "Big O notation" in loaded["transcript"]
