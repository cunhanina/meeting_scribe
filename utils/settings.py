"""
utils/settings.py
-----------------
Persists user preferences and auto-saved class/meeting sessions
under ~/.meeting_scribe/.
"""

from datetime import datetime
import json
import os
import re
from typing import Any, Optional


def _app_data_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".meeting_scribe")


def _config_path() -> str:
    return os.path.join(_app_data_dir(), "config.json")


def sessions_dir() -> str:
    path = os.path.join(_app_data_dir(), "sessions")
    os.makedirs(path, exist_ok=True)
    return path


DEFAULT_CONFIG: dict[str, Any] = {
    "source": "System Audio",
    "whisper_model": "small",
    "ollama_model": "",
    "language": "Auto → EN",
    "ai_mode": "Lecture Notes",
}


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    path = _config_path()
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass
    return cfg


def save_config(updates: dict[str, Any]) -> None:
    cfg = load_config()
    cfg.update(updates)
    os.makedirs(_app_data_dir(), exist_ok=True)
    try:
        with open(_config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def save_session(
    title: str,
    transcript: str,
    summary: str,
    mode: str = "",
    language: str = "",
) -> Optional[str]:
    """Auto-save a session JSON so notes/transcripts are never lost."""
    if not transcript.strip() and not summary.strip():
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    clean_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", title.strip()).strip().strip(".") if title.strip() else "Session"
    filename = f"{stamp} - {clean_title[:50]}.json"
    path = os.path.join(sessions_dir(), filename)
    payload = {
        "title": title.strip() or f"Session {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "mode": mode,
        "language": language,
        "transcript": transcript,
        "summary": summary,
    }
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        return path
    except Exception:
        return None


def list_sessions(limit: int = 30) -> list[dict[str, str]]:
    """Return recent saved sessions sorted newest-first."""
    sdir = sessions_dir()
    items: list[dict[str, str]] = []
    try:
        files = sorted(
            (f for f in os.listdir(sdir) if f.endswith(".json")),
            reverse=True,
        )[:limit]
        for fname in files:
            fpath = os.path.join(sdir, fname)
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                items.append({
                    "path": fpath,
                    "title": str(data.get("title", fname)),
                    "created_at": str(data.get("created_at", "")),
                    "mode": str(data.get("mode", "")),
                })
            except Exception:
                continue
    except Exception:
        pass
    return items


def load_session(path: str) -> Optional[dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None
