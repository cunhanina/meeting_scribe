"""
ui/app_window.py
----------------
Meeting Scribe — stark monochrome UI for recording, transcribing,
and generating study notes or meeting summaries locally.
"""

import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox
import traceback
from typing import Optional

import customtkinter as ctk

from ai.summarizer import OllamaClient, Summarizer
from ai.transcriber import Transcriber, TranscriptionSegment
from audio.recorder import (
    AudioDevice,
    AudioRecorder,
    AudioSource,
    list_mic_devices,
    list_system_devices,
)
from utils.exporter import export_to_file
from utils.settings import list_sessions, load_config, load_session, save_config, save_session

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# ── Monochrome palette ────────────────────────────────────────────────────────
C_BLACK      = "#000000"
C_WHITE      = "#FFFFFF"
C_GRAY_950   = "#0A0A0A"
C_GRAY_900   = "#111111"
C_GRAY_850   = "#161616"
C_GRAY_800   = "#1C1C1C"
C_GRAY_700   = "#2A2A2A"
C_GRAY_600   = "#383838"
C_GRAY_400   = "#666666"
C_GRAY_300   = "#888888"
C_GRAY_100   = "#E8E8E8"
C_WHITE_PURE = "#FFFFFF"
C_RED        = "#FF3B30"
C_AMBER      = "#FF9F0A"
C_GREEN      = "#30D158"

WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v2", "large-v3"]

LANGUAGE_OPTIONS = {
    "Auto → EN":      (None, "en"),
    "Auto → PT-BR":   (None, "pt-BR"),
    "English":        ("en", "en"),
    "Português (BR)": ("pt", "pt-BR"),
}

AI_MODES = {
    "Lecture Notes":    "lecture_notes",
    "Study Flashcards": "study_flashcards",
    "Meeting Summary":  "meeting_summary",
    "Translate":        "translate",
}

SOURCE_OPTIONS = {
    "System Audio": AudioSource.SYSTEM_ONLY,
    "Microphone":   AudioSource.MIC_ONLY,
    "Both":         AudioSource.BOTH,
}

POLL_MS = 50
TRANSCRIPT_PLACEHOLDER = (
    "MEETING SCRIBE — READY\n"
    "────────────────────────────────────────────────────\n\n"
    "1. Select System Audio (class audio only), Microphone, or Both.\n"
    "2. Press RECORD (⌘R) or click LOAD FILE (⌘O) to import a recording.\n"
    "3. Press PAUSE (⌘P) anytime during class breaks.\n"
    "4. Click PROCESS WITH AI to generate Lecture Notes or Flashcards.\n"
    "5. Click EXPORT .MD (⌘S) or COPY to save to Notion / Obsidian."
)
SUMMARY_PLACEHOLDER = "AI study notes or summary will appear here.\n\nTranscribe first, then click PROCESS WITH AI."


class AppWindow(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Meeting Scribe")
        self.geometry("1320x880")
        self.minsize(1040, 720)
        self.configure(fg_color=C_GRAY_950)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._mono_family = self._pick_mono_font()

        try:
            icon_path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "assets",
                "icon.png",
            )
            icon_img = tk.PhotoImage(file=icon_path)
            self.iconphoto(True, icon_img)
        except Exception as e:
            print(f"Icon not found or failed to load: {e}", file=sys.stderr)

        self._recording    = False
        self._paused       = False
        self._processing   = False
        self._recorder: Optional[AudioRecorder] = None
        self._segments:  list[TranscriptionSegment] = []
        self._summary_text = ""
        self._wav_path: Optional[str] = None
        self._audio_level  = 0.0
        self._timer_job: Optional[str] = None
        self._sys_devices: list[AudioDevice] = []
        self._mic_devices: list[AudioDevice] = []
        self._active_tab   = "transcription"
        self._has_transcript = False
        self._has_summary    = False

        self._transcribe_cancel = threading.Event()
        self._loading_active = False
        self._spinner_chars  = ["◴", "◷", "◶", "◵"]
        self._spinner_idx    = 0
        self._spinner_job: Optional[str] = None

        self._gui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._config      = load_config()
        self._transcriber = Transcriber()
        self._ollama      = OllamaClient()
        self._summarizer  = Summarizer(self._ollama)

        self._build_ui()
        self._apply_saved_config()
        self._bind_shortcuts()
        self._refresh_devices()
        self._refresh_ollama_models()
        self._poll_gui_queue()
        self._on_source_change()

        threading.Thread(target=self._preload_whisper, daemon=True).start()

    # ── Whisper preload ───────────────────────────────────────────────────────

    def _preload_whisper(self) -> None:
        self._gui_queue.put(("busy_overlay", "Loading Whisper model..."))
        try:
            self._transcriber.load_model()
            self._gui_queue.put(("ready", "Ready"))
        except Exception as e:
            self._gui_queue.put(("error", f"Whisper failed: {e}"))

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=0, minsize=330)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_main()

    def _build_sidebar(self) -> None:
        sb = ctk.CTkFrame(self, fg_color=C_GRAY_900, corner_radius=0, width=330)
        sb.grid(row=0, column=0, sticky="nsew")
        sb.grid_propagate(False)
        sb.grid_columnconfigure(0, weight=1)

        # ── Wordmark ──────────────────────────────────────────────────────────
        wm = ctk.CTkFrame(sb, fg_color="transparent")
        wm.grid(row=0, column=0, sticky="ew", padx=24, pady=(28, 12))
        ctk.CTkLabel(
            wm, text="MEETING",
            font=ctk.CTkFont(family="Helvetica Neue", size=12, weight="bold"),
            text_color=C_WHITE_PURE, anchor="w",
        ).pack(side="left")
        ctk.CTkLabel(
            wm, text="SCRIBE",
            font=ctk.CTkFont(family="Helvetica Neue", size=12, weight="bold"),
            text_color=C_GRAY_400, anchor="w",
        ).pack(side="left", padx=(4, 0))

        # ── Session Title ─────────────────────────────────────────────────────
        self._entry_title = ctk.CTkEntry(
            sb,
            placeholder_text="Title (e.g. CS101 - Lecture 4)",
            height=30,
            font=ctk.CTkFont(family="Helvetica Neue", size=11),
            fg_color=C_GRAY_950, border_color=C_GRAY_700, border_width=1,
            text_color=C_GRAY_100, placeholder_text_color=C_GRAY_400,
            corner_radius=0,
        )
        self._entry_title.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 8))

        # ── Record / Pause controls ───────────────────────────────────────────
        rec_outer = ctk.CTkFrame(sb, fg_color="transparent")
        rec_outer.grid(row=2, column=0, sticky="ew", padx=24, pady=(6, 0))
        rec_outer.grid_columnconfigure(0, weight=1)
        rec_outer.grid_columnconfigure(1, weight=0)

        self._btn_record = ctk.CTkButton(
            rec_outer, text="RECORD", height=42,
            font=ctk.CTkFont(family="Helvetica Neue", size=12, weight="bold"),
            fg_color=C_WHITE_PURE, hover_color=C_GRAY_100,
            text_color=C_BLACK, corner_radius=0,
            command=self._toggle_recording,
        )
        self._btn_record.grid(row=0, column=0, columnspan=2, sticky="ew")

        self._btn_pause = ctk.CTkButton(
            rec_outer, text="PAUSE", height=42, width=88,
            font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
            fg_color=C_GRAY_800, hover_color=C_GRAY_700,
            border_width=1, border_color=C_GRAY_600,
            text_color=C_WHITE_PURE, corner_radius=0,
            command=self._toggle_pause,
        )
        self._btn_pause.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        self._btn_pause.grid_remove()

        timer_row = ctk.CTkFrame(rec_outer, fg_color="transparent")
        timer_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        timer_row.grid_columnconfigure(2, weight=1)

        self._dot = ctk.CTkLabel(
            timer_row, text="●", font=ctk.CTkFont(size=9),
            text_color=C_GRAY_600, width=14,
        )
        self._dot.grid(row=0, column=0, sticky="w")

        self._lbl_timer = ctk.CTkLabel(
            timer_row, text="00:00",
            font=ctk.CTkFont(family=self._mono_family, size=12, weight="bold"),
            text_color=C_GRAY_400,
        )
        self._lbl_timer.grid(row=0, column=1, sticky="w", padx=(6, 0))

        self._vu_canvas = tk.Canvas(
            timer_row, height=3, bg=C_GRAY_900, bd=0, highlightthickness=0,
        )
        self._vu_canvas.grid(row=0, column=2, sticky="ew", padx=(12, 0))
        self._vu_canvas.bind("<Configure>", lambda _: self._update_vu(self._audio_level))

        # ── Source ────────────────────────────────────────────────────────────
        self._label_section(sb, "SOURCE", row=4)
        src_frame = ctk.CTkFrame(sb, fg_color="transparent")
        src_frame.grid(row=5, column=0, sticky="ew", padx=24)
        src_frame.grid_columnconfigure(0, weight=1)

        self._combo_source = self._make_labeled_combo(
            src_frame, "Input", 0, list(SOURCE_OPTIONS.keys()), "System Audio",
            command=self._on_source_change,
        )

        # ── Devices ───────────────────────────────────────────────────────────
        self._label_section(sb, "DEVICES", row=6, refresh_cmd=self._refresh_devices)
        dev_frame = ctk.CTkFrame(sb, fg_color="transparent")
        dev_frame.grid(row=7, column=0, sticky="ew", padx=24)
        dev_frame.grid_columnconfigure(0, weight=1)

        self._combo_device = self._make_labeled_combo(dev_frame, "System", 0)
        self._combo_mic = self._make_labeled_combo(dev_frame, "Mic", 1)

        # ── Models ────────────────────────────────────────────────────────────
        self._label_section(sb, "MODEL", row=8, refresh_cmd=self._refresh_ollama_models)
        mod_frame = ctk.CTkFrame(sb, fg_color="transparent")
        mod_frame.grid(row=9, column=0, sticky="ew", padx=24)
        mod_frame.grid_columnconfigure(0, weight=1)

        self._combo_whisper = self._make_labeled_combo(mod_frame, "Whisper", 0, WHISPER_MODELS, "small")
        self._combo_ollama = self._make_labeled_combo(mod_frame, "Ollama", 1, ["Checking..."])

        # ── Settings ──────────────────────────────────────────────────────────
        self._label_section(sb, "SETTINGS", row=10)
        cfg_frame = ctk.CTkFrame(sb, fg_color="transparent")
        cfg_frame.grid(row=11, column=0, sticky="ew", padx=24)
        cfg_frame.grid_columnconfigure(0, weight=1)

        self._combo_language = self._make_labeled_combo(
            cfg_frame, "Language", 0, list(LANGUAGE_OPTIONS.keys()), "Auto → EN"
        )
        self._combo_mode = self._make_labeled_combo(
            cfg_frame, "AI Mode", 1, list(AI_MODES.keys()), "Lecture Notes"
        )

        sb.grid_rowconfigure(99, weight=1)

        # ── Footer ────────────────────────────────────────────────────────────
        footer = ctk.CTkFrame(sb, fg_color="transparent")
        footer.grid(row=100, column=0, sticky="ew", padx=24, pady=(0, 14))
        footer.grid_columnconfigure(0, weight=1)

        self._btn_process = ctk.CTkButton(
            footer, text="PROCESS WITH AI", height=40,
            font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
            fg_color=C_GRAY_800, hover_color=C_GRAY_700,
            border_width=1, border_color=C_GRAY_600,
            text_color=C_WHITE_PURE, corner_radius=0,
            command=self._run_ai_processing,
        )
        self._btn_process.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        self._btn_export = ctk.CTkButton(
            footer, text="EXPORT .MD", height=34,
            font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_800,
            border_width=1, border_color=C_GRAY_600,
            text_color=C_GRAY_300, corner_radius=0,
            command=self._export_markdown,
        )
        self._btn_export.grid(row=1, column=0, sticky="ew")

        self._lbl_ollama_status = ctk.CTkLabel(
            sb, text="○  Ollama offline",
            font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
            text_color=C_GRAY_400, anchor="w",
        )
        self._lbl_ollama_status.grid(row=101, column=0, sticky="w", padx=24, pady=(0, 18))

    def _build_main(self) -> None:
        main = ctk.CTkFrame(self, fg_color=C_GRAY_850, corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_rowconfigure(1, weight=1)
        main.grid_columnconfigure(0, weight=1)

        # ── Top bar ───────────────────────────────────────────────────────────
        topbar = ctk.CTkFrame(main, fg_color=C_GRAY_850, height=52, corner_radius=0)
        topbar.grid(row=0, column=0, sticky="ew")
        topbar.grid_propagate(False)
        topbar.grid_columnconfigure(1, weight=1)

        tab_frame = ctk.CTkFrame(topbar, fg_color="transparent")
        tab_frame.grid(row=0, column=0, sticky="w", padx=24)

        self._btn_tab_trans = self._make_tab_btn(tab_frame, "Transcript", lambda: self._switch_tab("transcription"))
        self._btn_tab_trans.pack(side="left", padx=(0, 2))
        self._btn_tab_summ = self._make_tab_btn(tab_frame, "Notes", lambda: self._switch_tab("summary"))
        self._btn_tab_summ.pack(side="left")

        action_frame = ctk.CTkFrame(topbar, fg_color="transparent")
        action_frame.grid(row=0, column=2, sticky="e", padx=(0, 12))

        self._btn_load_file = ctk.CTkButton(
            action_frame, text="LOAD FILE", height=26, width=82,
            font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_700,
            border_width=1, border_color=C_GRAY_600,
            text_color=C_GRAY_100, corner_radius=0,
            command=self._load_audio_file,
        )
        self._btn_load_file.pack(side="left", padx=(0, 6))

        self._btn_history = ctk.CTkButton(
            action_frame, text="HISTORY", height=26, width=72,
            font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_700,
            border_width=1, border_color=C_GRAY_600,
            text_color=C_GRAY_100, corner_radius=0,
            command=self._open_history_modal,
        )
        self._btn_history.pack(side="left", padx=(0, 6))

        self._btn_copy = ctk.CTkButton(
            action_frame, text="COPY", height=26, width=56,
            font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_700,
            border_width=1, border_color=C_GRAY_600,
            text_color=C_GRAY_100, corner_radius=0,
            command=self._copy_active_tab,
        )
        self._btn_copy.pack(side="left", padx=(0, 6))

        self._btn_cancel = ctk.CTkButton(
            action_frame, text="CANCEL", height=26, width=68,
            font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_700,
            border_width=1, border_color=C_RED,
            text_color=C_RED, corner_radius=0,
            command=self._cancel_processing,
        )
        self._btn_cancel.pack(side="left", padx=(0, 6))
        self._btn_cancel.pack_forget()

        self._btn_reset = ctk.CTkButton(
            action_frame, text="RESET", height=26, width=60,
            font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_700,
            border_width=1, border_color=C_GRAY_600,
            text_color=C_WHITE_PURE, corner_radius=0,
            command=self._reset_app,
        )
        self._btn_reset.pack(side="left")
        self._btn_reset.pack_forget()

        self._lbl_status = ctk.CTkLabel(
            topbar, text="Ready",
            font=ctk.CTkFont(family="Helvetica Neue", size=11),
            text_color=C_GRAY_400, anchor="e",
        )
        self._lbl_status.grid(row=0, column=3, sticky="e", padx=(8, 24))

        ctk.CTkFrame(main, fg_color=C_GRAY_600, height=1, corner_radius=0).grid(
            row=0, column=0, sticky="sew"
        )

        # ── Content Area ──────────────────────────────────────────────────────
        self._content = ctk.CTkFrame(main, fg_color="transparent", corner_radius=0)
        self._content.grid(row=1, column=0, sticky="nsew")
        self._content.grid_rowconfigure(0, weight=1)
        self._content.grid_columnconfigure(0, weight=1)

        self._frame_trans = ctk.CTkFrame(self._content, fg_color="transparent", corner_radius=0)
        self._frame_trans.grid(row=0, column=0, sticky="nsew")
        self._frame_trans.grid_rowconfigure(0, weight=1)
        self._frame_trans.grid_columnconfigure(0, weight=1)

        self._txt_transcription = ctk.CTkTextbox(
            self._frame_trans,
            font=ctk.CTkFont(family=self._mono_family, size=13),
            fg_color="transparent", text_color=C_GRAY_100,
            border_width=0, corner_radius=0, wrap="word",
            scrollbar_button_color=C_GRAY_700,
            scrollbar_button_hover_color=C_GRAY_600,
        )
        self._txt_transcription._textbox.configure(spacing1=2, spacing3=4)
        self._txt_transcription._textbox.tag_config("ts", foreground=C_GRAY_400)
        self._txt_transcription.grid(row=0, column=0, sticky="nsew", padx=40, pady=32)
        self._transcription_placeholder()

        self._frame_summ = ctk.CTkFrame(self._content, fg_color="transparent", corner_radius=0)
        self._frame_summ.grid(row=0, column=0, sticky="nsew")
        self._frame_summ.grid_rowconfigure(0, weight=1)
        self._frame_summ.grid_columnconfigure(0, weight=1)

        self._txt_summary = ctk.CTkTextbox(
            self._frame_summ,
            font=ctk.CTkFont(family="Helvetica Neue", size=13),
            fg_color="transparent", text_color=C_GRAY_100,
            border_width=0, corner_radius=0, wrap="word",
            scrollbar_button_color=C_GRAY_700,
            scrollbar_button_hover_color=C_GRAY_600,
        )
        self._txt_summary.grid(row=0, column=0, sticky="nsew", padx=40, pady=32)
        self._summary_placeholder()

        # ── Bottom stats bar ──────────────────────────────────────────────────
        stats_bar = ctk.CTkFrame(main, fg_color=C_GRAY_900, height=28, corner_radius=0)
        stats_bar.grid(row=2, column=0, sticky="ew")
        stats_bar.grid_propagate(False)
        self._lbl_stats = ctk.CTkLabel(
            stats_bar, text="0 words · 0 segments",
            font=ctk.CTkFont(family=self._mono_family, size=10),
            text_color=C_GRAY_400, anchor="w",
        )
        self._lbl_stats.pack(side="left", padx=24)
        ctk.CTkLabel(
            stats_bar, text="⌘R Record  ·  ⌘P Pause  ·  ⌘O Load  ·  ⌘S Export",
            font=ctk.CTkFont(family="Helvetica Neue", size=10),
            text_color=C_GRAY_400, anchor="e",
        ).pack(side="right", padx=24)

        # ── Loading Overlay (used only for blocking startup model load) ───────
        self._overlay = ctk.CTkFrame(
            self._content, fg_color=C_GRAY_900, corner_radius=0,
            border_color=C_GRAY_600, border_width=1,
        )
        self._lbl_spinner = ctk.CTkLabel(
            self._overlay, text="◴",
            font=ctk.CTkFont(size=32), text_color=C_WHITE_PURE,
        )
        self._lbl_spinner.pack(pady=(32, 12))
        self._lbl_overlay_text = ctk.CTkLabel(
            self._overlay, text="Loading...",
            font=ctk.CTkFont(family="Helvetica Neue", size=12, weight="bold"),
            text_color=C_GRAY_100,
        )
        self._lbl_overlay_text.pack(pady=(0, 32), padx=64)

        self._switch_tab("transcription")

    # ── Config, Shortcuts, Stats & Markdown Styling ───────────────────────────

    def _pick_mono_font(self) -> str:
        preferred = (
            "JetBrains Mono",
            "SF Mono",
            "Menlo",
            "Consolas",
            "DejaVu Sans Mono",
            "Courier New",
        )
        try:
            available = set(tkfont.families(self))
            for fam in preferred:
                if fam in available:
                    return fam
        except Exception:
            pass
        return "Menlo" if sys.platform == "darwin" else "Courier New"

    def _apply_saved_config(self) -> None:
        cfg = self._config
        if cfg.get("source") in SOURCE_OPTIONS:
            self._combo_source.set(cfg["source"])
        if cfg.get("whisper_model") in WHISPER_MODELS:
            self._combo_whisper.set(cfg["whisper_model"])
        if cfg.get("language") in LANGUAGE_OPTIONS:
            self._combo_language.set(cfg["language"])
        if cfg.get("ai_mode") in AI_MODES:
            self._combo_mode.set(cfg["ai_mode"])

    def _save_ui_prefs(self) -> None:
        ollama_val = self._combo_ollama.get()
        save_config({
            "source": self._combo_source.get(),
            "whisper_model": self._combo_whisper.get(),
            "ollama_model": "" if ollama_val in ("Checking...", "Ollama offline", "No models installed") else ollama_val,
            "language": self._combo_language.get(),
            "ai_mode": self._combo_mode.get(),
        })

    def _bind_shortcuts(self) -> None:
        mod = "Command" if sys.platform == "darwin" else "Control"
        self.bind(f"<{mod}-r>", lambda _: self._toggle_recording())
        self.bind(f"<{mod}-p>", lambda _: self._toggle_pause())
        self.bind(f"<{mod}-o>", lambda _: self._load_audio_file())
        self.bind(f"<{mod}-s>", lambda _: self._export_markdown())

    def _update_stats(self) -> None:
        text = self._get_transcript_text()
        words = len(text.split()) if text else 0
        segs = len(self._segments)
        self._lbl_stats.configure(text=f"{words:,} words · {segs} segments")

    def _style_summary_markdown(self) -> None:
        tb = self._txt_summary._textbox
        tb.tag_config("h2", font=("Helvetica Neue", 15, "bold"), foreground=C_WHITE_PURE, spacing1=10, spacing3=4)
        tb.tag_config("h3", font=("Helvetica Neue", 13, "bold"), foreground=C_GRAY_100, spacing1=6, spacing3=2)
        tb.tag_config("bold", font=("Helvetica Neue", 13, "bold"), foreground=C_WHITE_PURE)

        content = self._txt_summary.get("1.0", "end")
        for idx, line in enumerate(content.splitlines(), start=1):
            if line.startswith("## "):
                tb.tag_add("h2", f"{idx}.0", f"{idx}.end")
            elif line.startswith("### "):
                tb.tag_add("h3", f"{idx}.0", f"{idx}.end")
            for m in re.finditer(r"\*\*(.+?)\*\*", line):
                tb.tag_add("bold", f"{idx}.{m.start()}", f"{idx}.{m.end()}")

    def _open_history_modal(self) -> None:
        sessions = list_sessions()
        win = ctk.CTkToplevel(self)
        win.title("Session History")
        win.geometry("560x440")
        win.configure(fg_color=C_GRAY_900)
        win.transient(self)
        win.grab_set()

        ctk.CTkLabel(
            win, text="SAVED SESSIONS",
            font=ctk.CTkFont(family="Helvetica Neue", size=12, weight="bold"),
            text_color=C_WHITE_PURE, anchor="w",
        ).pack(fill="x", padx=20, pady=(18, 10))

        scroll = ctk.CTkScrollableFrame(win, fg_color=C_GRAY_950, corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=20, pady=(0, 16))

        if not sessions:
            ctk.CTkLabel(
                scroll,
                text="No saved sessions yet.\nTranscriptions and AI notes are auto-saved here.",
                font=ctk.CTkFont(family="Helvetica Neue", size=12),
                text_color=C_GRAY_400,
            ).pack(pady=40)
            return

        def load_item(path: str) -> None:
            data = load_session(path)
            if not data:
                return
            self._entry_title.delete(0, "end")
            self._entry_title.insert(0, data.get("title", ""))

            transcript = data.get("transcript", "")
            summary = data.get("summary", "")

            self._txt_transcription.configure(state="normal")
            self._txt_transcription.delete("1.0", "end")
            if transcript:
                self._txt_transcription.insert("1.0", transcript)
                self._has_transcript = True
            else:
                self._transcription_placeholder()
                self._has_transcript = False

            self._txt_summary.configure(state="normal")
            self._txt_summary.delete("1.0", "end")
            if summary:
                self._txt_summary.insert("1.0", summary)
                self._summary_text = summary
                self._has_summary = True
                self._style_summary_markdown()
            else:
                self._summary_placeholder()
                self._summary_text = ""
                self._has_summary = False

            self._segments = []
            self._update_stats()
            self._set_ready("Session loaded")
            win.destroy()

        for item in sessions:
            row = ctk.CTkFrame(scroll, fg_color=C_GRAY_900, corner_radius=0, border_width=1, border_color=C_GRAY_700)
            row.pack(fill="x", pady=(0, 8), padx=4)
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=12, pady=8)
            ctk.CTkLabel(
                info, text=item["title"],
                font=ctk.CTkFont(family="Helvetica Neue", size=12, weight="bold"),
                text_color=C_WHITE_PURE, anchor="w",
            ).pack(fill="x")
            meta = f"{item['created_at']}  ·  {item['mode']}" if item["mode"] else item["created_at"]
            ctk.CTkLabel(
                info, text=meta,
                font=ctk.CTkFont(family=self._mono_family, size=10),
                text_color=C_GRAY_400, anchor="w",
            ).pack(fill="x")
            ctk.CTkButton(
                row, text="OPEN", width=64, height=28,
                font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
                fg_color=C_GRAY_800, hover_color=C_GRAY_700,
                text_color=C_WHITE_PURE, corner_radius=0,
                command=lambda p=item["path"]: load_item(p),
            ).pack(side="right", padx=12)

    # ── Widget helpers ────────────────────────────────────────────────────────

    def _make_labeled_combo(self, parent, label_text, row, values=None, default=None, command=None):
        if values is None:
            values = ["Loading..."]
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            frame, text=label_text,
            font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
            text_color=C_GRAY_400, anchor="w", width=76,
        ).grid(row=0, column=0, sticky="w")

        cb = ctk.CTkComboBox(
            frame, values=values, state="readonly",
            font=ctk.CTkFont(family="Helvetica Neue", size=11),
            fg_color=C_GRAY_900, border_color=C_GRAY_700, border_width=1,
            button_color=C_GRAY_800, button_hover_color=C_GRAY_700,
            dropdown_fg_color=C_GRAY_900, dropdown_hover_color=C_GRAY_800,
            text_color=C_GRAY_100, dropdown_text_color=C_GRAY_100,
            corner_radius=0, height=28, command=command,
        )
        cb.grid(row=0, column=1, sticky="ew")
        if default:
            cb.set(default)
        return cb

    def _make_tab_btn(self, parent, text, command):
        return ctk.CTkButton(
            parent, text=text, height=30, width=92,
            font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_800,
            text_color=C_GRAY_400, corner_radius=0,
            command=command,
        )

    def _label_section(self, parent, text, row, refresh_cmd=None):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=row, column=0, sticky="ew", padx=24, pady=(16, 8))
        frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            frame, text=text,
            font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
            text_color=C_WHITE_PURE, anchor="w",
        ).grid(row=0, column=0, sticky="w")

        if refresh_cmd:
            btn = ctk.CTkButton(
                frame, text="⟳", width=24, height=20,
                font=ctk.CTkFont(size=14, weight="bold"),
                fg_color="transparent", hover_color=C_GRAY_800,
                text_color=C_GRAY_400, corner_radius=0,
                command=refresh_cmd,
            )
            btn.grid(row=0, column=1, sticky="e")

    # ── Visibility & Layout states ────────────────────────────────────────────

    def _set_busy_overlay(self, msg: str) -> None:
        self._lbl_status.configure(text=msg, text_color=C_GRAY_300)
        self._lbl_overlay_text.configure(text=msg)
        self._overlay.place(relx=0.5, rely=0.5, anchor="center")
        self._overlay.lift()
        self._loading_active = True
        if not self._spinner_job:
            self._animate_spinner()

    def _set_streaming_busy(self, msg: str) -> None:
        self._processing = True
        self._overlay.place_forget()
        self._btn_reset.pack_forget()
        self._btn_cancel.pack(side="left", padx=(0, 6))
        self._lbl_status.configure(text=msg, text_color=C_AMBER)

    def _set_ready(self, msg: str) -> None:
        self._loading_active = False
        self._processing = False
        if self._spinner_job:
            self.after_cancel(self._spinner_job)
            self._spinner_job = None

        self._overlay.place_forget()
        self._btn_cancel.pack_forget()
        self._lbl_status.configure(text=msg, text_color=C_GRAY_400)

        if self._has_transcript or self._has_summary:
            self._btn_reset.pack(side="left")

    def _animate_spinner(self) -> None:
        if self._loading_active:
            self._spinner_idx = (self._spinner_idx + 1) % len(self._spinner_chars)
            self._lbl_spinner.configure(text=self._spinner_chars[self._spinner_idx])
            self._spinner_job = self.after(150, self._animate_spinner)

    def _reset_app(self) -> None:
        self._segments = []
        self._summary_text = ""
        self._wav_path = None
        self._has_transcript = False
        self._has_summary = False
        self._transcription_placeholder()
        self._summary_placeholder()
        self._btn_reset.pack_forget()
        self._set_ready("Ready")

    def _switch_tab(self, tab: str) -> None:
        self._active_tab = tab
        if tab == "transcription":
            self._frame_trans.lift()
            self._btn_tab_trans.configure(text_color=C_WHITE_PURE, fg_color=C_GRAY_800)
            self._btn_tab_summ.configure(text_color=C_GRAY_400, fg_color="transparent")
        else:
            self._frame_summ.lift()
            self._btn_tab_summ.configure(text_color=C_WHITE_PURE, fg_color=C_GRAY_800)
            self._btn_tab_trans.configure(text_color=C_GRAY_400, fg_color="transparent")

        if self._loading_active:
            self._overlay.lift()

    # ── Placeholders ──────────────────────────────────────────────────────────

    def _transcription_placeholder(self) -> None:
        self._txt_transcription.configure(state="normal")
        self._txt_transcription.delete("1.0", "end")
        self._txt_transcription.insert("1.0", TRANSCRIPT_PLACEHOLDER)

    def _summary_placeholder(self) -> None:
        self._txt_summary.configure(state="normal")
        self._txt_summary.delete("1.0", "end")
        self._txt_summary.insert("1.0", SUMMARY_PLACEHOLDER)

    # ── Source toggle ─────────────────────────────────────────────────────────

    def _on_source_change(self, choice=None) -> None:
        source      = SOURCE_OPTIONS[self._combo_source.get()]
        show_system = source in (AudioSource.SYSTEM_ONLY, AudioSource.BOTH)
        show_mic    = source in (AudioSource.MIC_ONLY,    AudioSource.BOTH)
        self._combo_device.configure(state="readonly" if show_system else "disabled")
        self._combo_mic.configure(state="readonly"    if show_mic    else "disabled")

    # ── Devices ───────────────────────────────────────────────────────────────

    def _refresh_devices(self) -> None:
        self._sys_devices = list_system_devices(auto_compile_native=False)
        self._mic_devices = list_mic_devices()

        sys_names = [d.name for d in self._sys_devices] or ["No virtual device (Install BlackHole)"]
        mic_names = [d.name for d in self._mic_devices] or ["No microphone found"]

        self._combo_device.configure(values=sys_names)
        self._combo_device.set(sys_names[0])

        mic_default = mic_names[0]
        for name in mic_names:
            nl = name.lower()
            if "macbook" in nl or "built-in" in nl or "mic" in nl:
                mic_default = name
                break
        self._combo_mic.configure(values=mic_names)
        self._combo_mic.set(mic_default)

        if not self._sys_devices and self._combo_source.get() == "System Audio":
            self._combo_source.set("Microphone")

        self._on_source_change()

    def _get_system_device(self, name: str) -> Optional[AudioDevice]:
        for d in self._sys_devices:
            if d.name == name:
                return d
        return None

    def _get_mic_device(self, name: str) -> Optional[AudioDevice]:
        for d in self._mic_devices:
            if d.name == name:
                return d
        return None

    def _refresh_ollama_models(self) -> None:
        def worker():
            models    = self._ollama.list_models()
            available = self._ollama.is_available()
            self._gui_queue.put(("ollama_models", (models, available)))
        threading.Thread(target=worker, daemon=True).start()

    # ── Recording ─────────────────────────────────────────────────────────────

    def _toggle_recording(self) -> None:
        if self._recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _toggle_pause(self) -> None:
        if not self._recording or not self._recorder:
            return
        if self._paused:
            self._recorder.resume()
            self._paused = False
            self._btn_pause.configure(text="PAUSE", text_color=C_WHITE_PURE)
            self._dot.configure(text_color=C_RED)
            self._set_ready("Recording")
        else:
            self._recorder.pause()
            self._paused = True
            self._btn_pause.configure(text="RESUME", text_color=C_AMBER)
            self._dot.configure(text_color=C_AMBER)
            self._set_ready("Paused")

    def _start_recording(self) -> None:
        if self._processing:
            messagebox.showwarning("Busy", "Wait for current processing to finish or click CANCEL.")
            return

        source     = SOURCE_OPTIONS[self._combo_source.get()]
        sys_device = self._get_system_device(self._combo_device.get()) if source in (AudioSource.SYSTEM_ONLY, AudioSource.BOTH) else None
        mic_device = self._get_mic_device(self._combo_mic.get())       if source in (AudioSource.MIC_ONLY,    AudioSource.BOTH) else None

        if source == AudioSource.MIC_ONLY and mic_device is None:
            messagebox.showerror("Error", "No microphone found.")
            return
        if source in (AudioSource.SYSTEM_ONLY, AudioSource.BOTH) and sys_device is None:
            messagebox.showerror(
                "System Audio Unavailable",
                "No system audio capture device was found.\n\n"
                "On macOS, run setup.sh (requires Xcode Command Line Tools) for native capture, "
                "or install BlackHole 2ch and create a Multi-Output Device in Audio MIDI Setup.",
            )
            return
        if source == AudioSource.BOTH and mic_device is None:
            messagebox.showerror("Error", "Select a valid microphone device.")
            return

        self._segments       = []
        self._summary_text   = ""
        self._has_transcript = False
        self._has_summary    = False
        self._transcription_placeholder()
        self._summary_placeholder()
        self._btn_reset.pack_forget()

        try:
            self._recorder = AudioRecorder(
                source=source,
                device=sys_device,
                mic_device=mic_device,
                on_status=lambda s: self._gui_queue.put(("rec_status", s)),
                on_level=lambda l: self._gui_queue.put(("audio_level", l)),
            )
            self._recorder.start()
        except (RuntimeError, ValueError) as exc:
            msg = str(exc)
            if sys.platform == "darwin" and ("Screen & System Audio" in msg or "TCC" in msg):
                open_settings = messagebox.askyesno(
                    "macOS Permission Required",
                    f"{msg}\n\n"
                    "In System Settings → Privacy & Security → Screen & System Audio Recording:\n"
                    "1. Toggle ON the app you launched Meeting Scribe from (e.g., Terminal, iTerm, or VS Code), AND/OR\n"
                    "2. Click '+' and add MeetingScribeAudioTap.app (we can reveal it in Finder).\n\n"
                    "Open Privacy Settings and reveal MeetingScribeAudioTap.app now?",
                )
                if open_settings:
                    import subprocess
                    subprocess.Popen([
                        "open",
                        "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
                    ])
                    app_bundle = os.path.join(
                        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "audio", "bin", "MeetingScribeAudioTap.app",
                    )
                    if os.path.exists(app_bundle):
                        subprocess.Popen(["open", "-R", app_bundle])
            else:
                messagebox.showerror("Recording Error", msg)
            return

        self._recording = True
        self._paused    = False
        self._btn_record.grid(row=0, column=0, columnspan=1, sticky="ew")
        self._btn_record.configure(
            text="STOP", fg_color=C_GRAY_800, hover_color=C_GRAY_700,
            text_color=C_RED, border_width=1, border_color=C_GRAY_600,
        )
        self._btn_pause.configure(text="PAUSE", text_color=C_WHITE_PURE)
        self._btn_pause.grid()
        self._dot.configure(text_color=C_RED)
        self._lbl_timer.configure(text_color=C_WHITE_PURE)
        self._tick_timer()
        self._set_ready("Recording")

    def _stop_recording(self) -> None:
        if not self._recorder:
            return
        self._recording = False
        self._paused    = False
        self._btn_pause.grid_remove()
        self._btn_record.grid(row=0, column=0, columnspan=2, sticky="ew")
        self._btn_record.configure(
            text="RECORD", fg_color=C_WHITE_PURE, hover_color=C_GRAY_100,
            text_color=C_BLACK, border_width=0,
        )
        self._dot.configure(text_color=C_GRAY_600)
        self._lbl_timer.configure(text_color=C_GRAY_400)

        if self._timer_job:
            self.after_cancel(self._timer_job)
            self._timer_job = None

        self._set_streaming_busy("Finalizing audio...")

        def worker():
            try:
                wav_path = self._recorder.stop()  # type: ignore[union-attr]
                self._gui_queue.put(("recording_done", wav_path))
            except Exception as exc:
                traceback.print_exc()
                self._gui_queue.put(("error", f"Stop failed: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _tick_timer(self) -> None:
        if not self._recording:
            return
        if self._recorder:
            elapsed = self._recorder.elapsed
            m, s = divmod(int(elapsed), 60)
            h, m = divmod(m, 60)
            self._lbl_timer.configure(
                text=f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
            )
        self._timer_job = self.after(500, self._tick_timer)

    # ── Load external audio/video file ────────────────────────────────────────

    def _load_audio_file(self) -> None:
        if self._recording or self._processing:
            messagebox.showwarning("Busy", "Stop recording or cancel current task first.")
            return
        path = filedialog.askopenfilename(
            title="Select Audio or Video File",
            filetypes=[
                ("Audio / Video", "*.wav *.mp3 *.m4a *.mp4 *.ogg *.flac *.webm"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        self._wav_path = path
        self._start_transcription(path)

    # ── Transcription ─────────────────────────────────────────────────────────

    def _start_transcription(self, audio_path: str) -> None:
        whisper_model = self._combo_whisper.get()
        lang_key      = self._combo_language.get()
        whisper_lang, _ = LANGUAGE_OPTIONS.get(lang_key, (None, "en"))

        self._wav_path = audio_path
        self._segments = []
        self._has_transcript = False
        self._transcribe_cancel.clear()

        self._switch_tab("transcription")
        self._txt_transcription.configure(state="normal")
        self._txt_transcription.delete("1.0", "end")
        self._set_streaming_busy(f"Transcribing ({whisper_model})...")

        def worker():
            try:
                self._transcriber.change_model(whisper_model)
                segments = self._transcriber.transcribe(
                    audio_path,
                    language=whisper_lang,
                    on_segment=lambda seg: self._gui_queue.put(("segment", seg)),
                    on_progress=lambda msg: self._gui_queue.put(("stream_status", msg)),
                    cancel_event=self._transcribe_cancel,
                )
                self._gui_queue.put(("transcription_done", segments))
            except Exception as exc:
                traceback.print_exc()
                self._gui_queue.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    # ── AI ────────────────────────────────────────────────────────────────────

    def _get_transcript_text(self) -> str:
        text = self._txt_transcription.get("1.0", "end").strip()
        if not text or text == TRANSCRIPT_PLACEHOLDER.strip():
            return ""
        return text

    def _run_ai_processing(self) -> None:
        if self._processing:
            return

        transcript_text = self._get_transcript_text()
        if not transcript_text:
            messagebox.showwarning("No Transcript", "Record or load an audio file first.")
            return

        model = self._combo_ollama.get()
        if not model or model in ("Checking...", "Ollama offline", "No models installed"):
            messagebox.showerror("Ollama Unavailable", "Start Ollama first: ollama serve")
            return

        mode_key  = self._combo_mode.get()
        mode      = AI_MODES.get(mode_key, "lecture_notes")
        lang_key  = self._combo_language.get()
        _, out_lang = LANGUAGE_OPTIONS.get(lang_key, (None, "en"))

        self._summary_text = ""
        self._has_summary  = False
        self._txt_summary.configure(state="normal")
        self._txt_summary.delete("1.0", "end")

        self._summarizer.set_language(out_lang)
        self._switch_tab("summary")
        self._set_streaming_busy(f"Generating ({model})...")

        self._summarizer.process_async(
            transcription=transcript_text,
            model=model,
            mode=mode,
            on_token=lambda t: self._gui_queue.put(("summary_token", t)),
            on_done=lambda t: self._gui_queue.put(("summary_done", t)),
            on_error=lambda e: self._gui_queue.put(("error", e)),
            on_status=lambda s: self._gui_queue.put(("stream_status", s)),
        )

    def _cancel_processing(self) -> None:
        self._transcribe_cancel.set()
        self._summarizer.cancel()
        self._set_ready("Cancelled")

    # ── Copy & Export ─────────────────────────────────────────────────────────

    def _copy_active_tab(self) -> None:
        if self._active_tab == "transcription":
            text = self._get_transcript_text()
        else:
            raw = self._txt_summary.get("1.0", "end").strip()
            text = "" if raw == SUMMARY_PLACEHOLDER.strip() else raw

        if not text:
            messagebox.showinfo("Nothing to Copy", "The current tab is empty.")
            return

        self.clipboard_clear()
        self.clipboard_append(text)
        self._set_ready("Copied to clipboard")

    def _export_markdown(self) -> None:
        transcript_text = self._get_transcript_text()
        raw_summary = self._txt_summary.get("1.0", "end").strip()
        summary_text = "" if raw_summary == SUMMARY_PLACEHOLDER.strip() else raw_summary

        if not transcript_text and not summary_text:
            messagebox.showwarning("Nothing to export", "No transcript or notes available.")
            return

        title = self._entry_title.get().strip()
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", title).strip("_").lower() if title else "notes"
        default_name = f"{slug}_{time.strftime('%Y%m%d_%H%M%S')}.md"

        path = filedialog.asksaveasfilename(
            defaultextension=".md",
            filetypes=[("Markdown", "*.md"), ("All files", "*.*")],
            initialfile=default_name,
        )
        if not path:
            return

        _, out_lang = LANGUAGE_OPTIONS.get(self._combo_language.get(), (None, "en"))
        source_label = self._combo_source.get()
        if source_label == "Microphone":
            device_label = self._combo_mic.get()
        elif source_label == "System Audio":
            device_label = self._combo_device.get()
        else:
            device_label = f"{self._combo_device.get()} + {self._combo_mic.get()}"

        try:
            out = export_to_file(
                segments=self._segments,
                summary=summary_text,
                output_path=path,
                device_name=device_label,
                whisper_model=self._combo_whisper.get(),
                ollama_model=self._combo_ollama.get(),
                language=out_lang,
                title=title,
                mode=self._combo_mode.get(),
                transcript_override=transcript_text,
            )
            messagebox.showinfo("Exported", f"Saved:\n{out}")
        except Exception as exc:
            traceback.print_exc()
            messagebox.showerror("Export Error", str(exc))

    # ── GUI queue ─────────────────────────────────────────────────────────────

    def _poll_gui_queue(self) -> None:
        try:
            while True:
                event, payload = self._gui_queue.get_nowait()
                self._dispatch(event, payload)
        except queue.Empty:
            pass
        self.after(POLL_MS, self._poll_gui_queue)

    def _dispatch(self, event: str, payload) -> None:
        if event == "busy_overlay":
            self._set_busy_overlay(str(payload))
        elif event == "ready":
            self._set_ready(str(payload))
        elif event == "stream_status":
            if self._processing:
                self._lbl_status.configure(text=str(payload), text_color=C_AMBER)
        elif event == "audio_level":
            self._audio_level = float(payload)
            self._update_vu(self._audio_level)
        elif event == "recording_done":
            self._start_transcription(str(payload))
        elif event == "segment":
            self._append_segment(payload)
        elif event == "transcription_done":
            self._segments = list(payload)
            self._has_transcript = bool(self._segments)
            self._update_stats()
            if not self._has_transcript and not self._transcribe_cancel.is_set():
                self._transcription_placeholder()
                self._set_ready("No speech detected")
            else:
                if self._has_transcript:
                    save_session(
                        title=self._entry_title.get(),
                        transcript=self._get_transcript_text(),
                        summary=self._summary_text,
                        mode=self._combo_mode.get(),
                        language=self._combo_language.get(),
                    )
                self._set_ready(f"Done — {len(self._segments)} segments")
        elif event == "summary_token":
            self._append_summary_token(str(payload))
        elif event == "summary_done":
            self._summary_text = str(payload)
            self._has_summary = bool(self._summary_text.strip())
            self._style_summary_markdown()
            if self._has_summary:
                save_session(
                    title=self._entry_title.get(),
                    transcript=self._get_transcript_text(),
                    summary=self._summary_text,
                    mode=self._combo_mode.get(),
                    language=self._combo_language.get(),
                )
            self._set_ready("Notes complete")
        elif event == "ollama_models":
            models, available = payload
            if available and models:
                self._combo_ollama.configure(values=models)
                saved_ollama = self._config.get("ollama_model", "")
                self._combo_ollama.set(saved_ollama if saved_ollama in models else models[0])
                self._lbl_ollama_status.configure(
                    text=f"●  Ollama online ({len(models)})", text_color=C_GREEN
                )
            elif available:
                self._combo_ollama.configure(values=["No models installed"])
                self._combo_ollama.set("No models installed")
                self._lbl_ollama_status.configure(text="○  No models", text_color=C_GRAY_400)
            else:
                self._combo_ollama.configure(values=["Ollama offline"])
                self._combo_ollama.set("Ollama offline")
                self._lbl_ollama_status.configure(text="○  Ollama offline", text_color=C_GRAY_400)
        elif event == "error":
            print(f"[Error] {payload}", file=sys.stderr)
            self._set_ready(f"Error: {payload}")
            messagebox.showerror("Error", str(payload))

    def _append_segment(self, seg: TranscriptionSegment) -> None:
        self._has_transcript = True
        ts = f"[{seg.format_timestamp(seg.start)}]"
        if seg.speaker:
            prefix = f"**{ts} {seg.speaker}:** "
        else:
            prefix = f"**{ts}** "
        start_idx = self._txt_transcription.index("end-1c")
        self._txt_transcription.insert("end", prefix)
        prefix_end = self._txt_transcription.index("end-1c")
        self._txt_transcription._textbox.tag_add("ts", start_idx, prefix_end)
        self._txt_transcription.insert("end", seg.text + "\n\n")
        self._txt_transcription.see("end")

    def _append_summary_token(self, token: str) -> None:
        self._has_summary = True
        self._txt_summary.insert("end", token)
        self._txt_summary.see("end")

    def _update_vu(self, level: float) -> None:
        w = self._vu_canvas.winfo_width()
        h = self._vu_canvas.winfo_height()
        if w < 2:
            return
        self._vu_canvas.delete("all")
        self._vu_canvas.create_rectangle(0, 0, w, h, fill=C_GRAY_700, outline="")
        bar_w = int(w * min(level, 1.0))
        if bar_w > 0:
            color = C_WHITE_PURE if level < 0.7 else C_AMBER if level < 0.9 else C_RED
            self._vu_canvas.create_rectangle(0, 0, bar_w, h, fill=color, outline="")

    def _on_close(self) -> None:
        self._save_ui_prefs()
        self._transcribe_cancel.set()
        if self._recording:
            try:
                self._recorder.stop()  # type: ignore[union-attr]
            except Exception:
                pass
        self._summarizer.cancel()
        self.destroy()
