"""
ui/app_window.py
----------------
Meeting Scribe — stark monochrome redesign.
Pure black/white, geometric, editorial spacing with centralized loading states.
"""

import os
import queue
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Optional

import customtkinter as ctk

from audio.recorder import AudioRecorder, AudioSource, list_input_devices, AudioDevice
from ai.transcriber import Transcriber, TranscriptionSegment
from ai.summarizer import Summarizer, OllamaClient
from utils.exporter import export_to_file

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
C_GREEN      = "#30D158"

WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v2", "large-v3"]
LANGUAGES      = {"English": "en", "Português (BR)": "pt-BR"}
WHISPER_LANG   = {"English": "en", "Português (BR)": "pt"}
AI_MODES       = {"Summarize / Resumir": "summarize", "Translate / Traduzir": "translate"}
POLL_MS        = 50

SOURCE_OPTIONS = {
    "Microphone":   AudioSource.MIC_ONLY,
    "System Audio": AudioSource.SYSTEM_ONLY,
    "Both":         AudioSource.BOTH,
}


class AppWindow(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Meeting Scribe")
        self.geometry("1280x860")
        self.minsize(1000, 700)
        self.configure(fg_color=C_GRAY_950)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # ── Setup App Icon ────────────────────────────────────────────────────
        try:
            # True means this icon applies to all future toplevel windows
            icon_img = tk.PhotoImage(file="assets/icon.png")
            self.iconphoto(True, icon_img)
        except Exception as e:
            print(f"Icon not found or failed to load: {e}", file=sys.stderr)
        # ──────────────────────────────────────────────────────────────────────

        self._recording    = False
        self._recorder: Optional[AudioRecorder] = None
        self._segments:  list[TranscriptionSegment] = []
        self._summary_text = ""
        self._wav_path: Optional[str] = None
        self._audio_level  = 0.0
        self._timer_job: Optional[str] = None
        self._devices: list[AudioDevice] = []
        self._active_tab   = "transcription"

        # Loading state variables
        self._loading_active = False
        self._spinner_chars  = ["◴", "◷", "◶", "◵"]
        self._spinner_idx    = 0
        self._spinner_job    = None

        self._gui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._transcriber = Transcriber()
        self._ollama      = OllamaClient()
        self._summarizer  = Summarizer(self._ollama)

        self._build_ui()
        self._refresh_devices()
        self._refresh_ollama_models()
        self._poll_gui_queue()
        self._on_source_change()

        threading.Thread(target=self._preload_whisper, daemon=True).start()

    # ── Whisper preload ───────────────────────────────────────────────────────

    def _preload_whisper(self) -> None:
        self._gui_queue.put(("busy", "Loading Whisper model..."))
        try:
            self._transcriber.load_model()
            self._gui_queue.put(("ready", "Ready"))
        except Exception as e:
            self._gui_queue.put(("error", f"Whisper failed: {e}"))

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=0, minsize=320)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_main()

    def _build_sidebar(self) -> None:
        sb = ctk.CTkFrame(self, fg_color=C_GRAY_900, corner_radius=0, width=320)
        sb.grid(row=0, column=0, sticky="nsew")
        sb.grid_propagate(False)
        sb.grid_columnconfigure(0, weight=1)

        # ── Wordmark ──────────────────────────────────────────────────────────
        wm = ctk.CTkFrame(sb, fg_color="transparent")
        wm.grid(row=0, column=0, sticky="ew", padx=24, pady=(32, 16))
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

        # ── Record button ─────────────────────────────────────────────────────
        rec_outer = ctk.CTkFrame(sb, fg_color="transparent")
        rec_outer.grid(row=2, column=0, sticky="ew", padx=24, pady=(10, 0))
        rec_outer.grid_columnconfigure(0, weight=1)

        self._btn_record = ctk.CTkButton(
            rec_outer, text="RECORD", height=44,
            font=ctk.CTkFont(family="Helvetica Neue", size=12, weight="bold"),
            fg_color=C_WHITE_PURE, hover_color=C_GRAY_100,
            text_color=C_BLACK, corner_radius=0,
            command=self._toggle_recording,
        )
        self._btn_record.grid(row=0, column=0, sticky="ew")

        timer_row = ctk.CTkFrame(rec_outer, fg_color="transparent")
        timer_row.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        timer_row.grid_columnconfigure(2, weight=1)

        self._dot = ctk.CTkLabel(
            timer_row, text="●", font=ctk.CTkFont(size=9),
            text_color=C_GRAY_600, width=14,
        )
        self._dot.grid(row=0, column=0, sticky="w")

        self._lbl_timer = ctk.CTkLabel(
            timer_row, text="00:00",
            font=ctk.CTkFont(family="Courier New", size=12, weight="bold"),
            text_color=C_GRAY_400,
        )
        self._lbl_timer.grid(row=0, column=1, sticky="w", padx=(6, 0))

        self._vu_canvas = tk.Canvas(
            timer_row, height=2, bg=C_GRAY_900, bd=0, highlightthickness=0,
        )
        self._vu_canvas.grid(row=0, column=2, sticky="ew", padx=(12, 0))
        self._vu_canvas.bind("<Configure>", lambda _: self._update_vu(self._audio_level))

        # ── Source ────────────────────────────────────────────────────────────
        self._label_section(sb, "SOURCE", row=4)
        src_frame = ctk.CTkFrame(sb, fg_color="transparent")
        src_frame.grid(row=5, column=0, sticky="ew", padx=24)
        src_frame.grid_columnconfigure(0, weight=1)
        
        self._combo_source = self._make_labeled_combo(
            src_frame, "Input", 0, list(SOURCE_OPTIONS.keys()), "Microphone", command=self._on_source_change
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

        self._combo_language = self._make_labeled_combo(cfg_frame, "Language", 0, list(LANGUAGES.keys()), "Português (BR)")
        self._combo_mode = self._make_labeled_combo(cfg_frame, "AI Mode", 1, list(AI_MODES.keys()), list(AI_MODES.keys())[0])

        sb.grid_rowconfigure(99, weight=1)

        # ── Footer ────────────────────────────────────────────────────────────
        footer = ctk.CTkFrame(sb, fg_color="transparent")
        footer.grid(row=100, column=0, sticky="ew", padx=24, pady=(0, 16))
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
            text_color=C_GRAY_400, corner_radius=0,
            command=self._export_markdown,
        )
        self._btn_export.grid(row=1, column=0, sticky="ew")

        self._lbl_ollama_status = ctk.CTkLabel(
            sb, text="○  Ollama offline",
            font=ctk.CTkFont(family="Helvetica Neue", size=10, weight="bold"),
            text_color=C_GRAY_400, anchor="w",
        )
        self._lbl_ollama_status.grid(row=101, column=0, sticky="w", padx=24, pady=(0, 20))

    def _build_main(self) -> None:
        main = ctk.CTkFrame(self, fg_color=C_GRAY_850, corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_rowconfigure(1, weight=1)
        main.grid_columnconfigure(0, weight=1)

        # ── Top bar ───────────────────────────────────────────────────────────
        topbar = ctk.CTkFrame(main, fg_color=C_GRAY_850, height=52, corner_radius=0)
        topbar.grid(row=0, column=0, sticky="ew")
        topbar.grid_propagate(False)
        topbar.grid_columnconfigure(1, weight=1) # Spacer

        tab_frame = ctk.CTkFrame(topbar, fg_color="transparent")
        tab_frame.grid(row=0, column=0, sticky="w", padx=24)

        self._btn_tab_trans = self._make_tab_btn(tab_frame, "Transcript", lambda: self._switch_tab("transcription"))
        self._btn_tab_trans.pack(side="left", padx=(0, 2))
        self._btn_tab_summ  = self._make_tab_btn(tab_frame, "Summary",    lambda: self._switch_tab("summary"))
        self._btn_tab_summ.pack(side="left")

        # Reset Button (Hidden Initially)
        self._btn_reset = ctk.CTkButton(
            topbar, text="RESET", height=26, width=64,
            font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_700,
            border_width=1, border_color=C_GRAY_600,
            text_color=C_WHITE_PURE, corner_radius=0,
            command=self._reset_app,
        )
        self._btn_reset.grid(row=0, column=2, sticky="e", padx=(0, 16))
        self._btn_reset.grid_remove() 

        self._lbl_status = ctk.CTkLabel(
            topbar, text="Ready",
            font=ctk.CTkFont(family="Helvetica Neue", size=11),
            text_color=C_GRAY_400, anchor="e",
        )
        self._lbl_status.grid(row=0, column=3, sticky="e", padx=24)

        ctk.CTkFrame(main, fg_color=C_GRAY_600, height=1, corner_radius=0).grid(
            row=0, column=0, sticky="sew")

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
            font=ctk.CTkFont(family="Courier New", size=13),
            fg_color="transparent", text_color=C_GRAY_100,
            border_width=0, corner_radius=0, wrap="word",
            scrollbar_button_color=C_GRAY_700,
            scrollbar_button_hover_color=C_GRAY_600,
        )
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

        # ── Loading Overlay ───────────────────────────────────────────────────
        self._overlay = ctk.CTkFrame(
            self._content, fg_color=C_GRAY_900, corner_radius=0, 
            border_color=C_GRAY_600, border_width=1
        )
        
        self._lbl_spinner = ctk.CTkLabel(
            self._overlay, text="◴", 
            font=ctk.CTkFont(size=32), text_color=C_WHITE_PURE
        )
        self._lbl_spinner.pack(pady=(32, 12))
        
        self._lbl_overlay_text = ctk.CTkLabel(
            self._overlay, text="Loading...", 
            font=ctk.CTkFont(family="Helvetica Neue", size=12, weight="bold"),
            text_color=C_GRAY_100
        )
        self._lbl_overlay_text.pack(pady=(0, 32), padx=64)

        self._switch_tab("transcription")

    # ── Widget helpers ────────────────────────────────────────────────────────

    def _make_labeled_combo(self, parent, label_text, row, values=None, default=None, command=None):
        if values is None:
            values = ["Loading..."]
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            frame, text=label_text,
            font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
            text_color=C_GRAY_400, anchor="w", width=80
        ).grid(row=0, column=0, sticky="w")

        cb = ctk.CTkComboBox(
            frame, values=values, state="readonly",
            font=ctk.CTkFont(family="Helvetica Neue", size=11),
            fg_color=C_GRAY_900, border_color=C_GRAY_700, border_width=1,
            button_color=C_GRAY_800, button_hover_color=C_GRAY_700,
            dropdown_fg_color=C_GRAY_900, dropdown_hover_color=C_GRAY_800,
            text_color=C_GRAY_100, dropdown_text_color=C_GRAY_100,
            corner_radius=0, height=28, command=command
        )
        cb.grid(row=0, column=1, sticky="ew")
        if default:
            cb.set(default)
        return cb

    def _make_tab_btn(self, parent, text, command):
        return ctk.CTkButton(
            parent, text=text, height=30, width=90,
            font=ctk.CTkFont(family="Helvetica Neue", size=11, weight="bold"),
            fg_color="transparent", hover_color=C_GRAY_800,
            text_color=C_GRAY_400, corner_radius=0,
            command=command,
        )

    def _label_section(self, parent, text, row, refresh_cmd=None):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=row, column=0, sticky="ew", padx=24, pady=(20, 12))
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
                command=refresh_cmd
            )
            btn.grid(row=0, column=1, sticky="e")

    # ── Visibility & Layout states ────────────────────────────────────────────

    def _set_busy(self, msg: str) -> None:
        self._lbl_status.grid_remove()
        self._btn_reset.grid_remove()
        self._lbl_overlay_text.configure(text=msg)
        self._overlay.place(relx=0.5, rely=0.5, anchor="center")
        self._overlay.lift()
        self._loading_active = True
        
        if not self._spinner_job:
            self._animate_spinner()

    def _set_ready(self, msg: str) -> None:
        self._loading_active = False
        if self._spinner_job:
            self.after_cancel(self._spinner_job)
            self._spinner_job = None
            
        self._overlay.place_forget()
        self._lbl_status.configure(text=msg)
        self._lbl_status.grid()

        if self._segments or self._summary_text:
            self._btn_reset.grid()

    def _animate_spinner(self) -> None:
        if self._loading_active:
            self._spinner_idx = (self._spinner_idx + 1) % len(self._spinner_chars)
            self._lbl_spinner.configure(text=self._spinner_chars[self._spinner_idx])
            self._spinner_job = self.after(150, self._animate_spinner)

    def _reset_app(self) -> None:
        self._segments = []
        self._summary_text = ""
        self._wav_path = None
        self._transcription_placeholder()
        self._summary_placeholder()
        self._btn_reset.grid_remove()
        self._set_ready("Ready")

    def _switch_tab(self, tab: str) -> None:
        self._active_tab = tab
        if tab == "transcription":
            self._frame_trans.lift()
            self._btn_tab_trans.configure(text_color=C_WHITE_PURE, fg_color=C_GRAY_800)
            self._btn_tab_summ.configure(text_color=C_GRAY_400,    fg_color="transparent")
        else:
            self._frame_summ.lift()
            self._btn_tab_summ.configure(text_color=C_WHITE_PURE,  fg_color=C_GRAY_800)
            self._btn_tab_trans.configure(text_color=C_GRAY_400,   fg_color="transparent")
            
        if self._loading_active:
            self._overlay.lift()

    # ── Placeholders ──────────────────────────────────────────────────────────

    def _transcription_placeholder(self) -> None:
        self._txt_transcription.configure(state="normal")
        self._txt_transcription.delete("1.0", "end")
        self._txt_transcription.insert(
            "1.0", "Transcript will appear here.\n\nSelect your audio source, then press RECORD.")
        self._txt_transcription.configure(state="disabled")

    def _summary_placeholder(self) -> None:
        self._txt_summary.configure(state="normal")
        self._txt_summary.delete("1.0", "end")
        self._txt_summary.insert(
            "1.0", "AI summary will appear here.\n\nTranscribe first, then click PROCESS WITH AI.")
        self._txt_summary.configure(state="disabled")

    # ── Source toggle ─────────────────────────────────────────────────────────

    def _on_source_change(self, choice=None) -> None:
        source      = SOURCE_OPTIONS[self._combo_source.get()]
        show_system = source in (AudioSource.SYSTEM_ONLY, AudioSource.BOTH)
        show_mic    = source in (AudioSource.MIC_ONLY,    AudioSource.BOTH)
        self._combo_device.configure(state="readonly" if show_system else "disabled")
        self._combo_mic.configure(state="readonly"    if show_mic    else "disabled")

    # ── Devices ───────────────────────────────────────────────────────────────

    def _refresh_devices(self) -> None:
        self._devices = list_input_devices()
        names = [d.name for d in self._devices] or ["No device found"]
        self._combo_device.configure(values=names)
        self._combo_mic.configure(values=names)

        sys_name = names[0]
        mic_name = names[min(1, len(names) - 1)]
        for name in names:
            nl = name.lower()
            if "blackhole" in nl or "cable" in nl or "stereo mix" in nl:
                sys_name = name
            if "mic" in nl or "macbook" in nl or "built-in" in nl:
                mic_name = name

        self._combo_device.set(sys_name)
        self._combo_mic.set(mic_name)
        self._on_source_change()

    def _get_device_by_name(self, name: str) -> Optional[AudioDevice]:
        for d in self._devices:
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

    def _start_recording(self) -> None:
        source     = SOURCE_OPTIONS[self._combo_source.get()]
        sys_device = self._get_device_by_name(self._combo_device.get()) if source in (AudioSource.SYSTEM_ONLY, AudioSource.BOTH) else None
        mic_device = self._get_device_by_name(self._combo_mic.get())    if source in (AudioSource.MIC_ONLY,    AudioSource.BOTH) else None

        if source == AudioSource.MIC_ONLY    and mic_device  is None:
            messagebox.showerror("Error", "Microphone not found.")
            return
        if source == AudioSource.SYSTEM_ONLY and sys_device  is None:
            messagebox.showerror("Error", "System device not found.")
            return
        if source == AudioSource.BOTH and (sys_device is None or mic_device is None):
            messagebox.showerror("Error", "Select valid devices for both sources.")
            return

        self._segments     = []
        self._summary_text = ""
        self._transcription_placeholder()
        self._summary_placeholder()
        self._btn_reset.grid_remove()

        try:
            self._recorder = AudioRecorder(
                source=source, device=sys_device, mic_device=mic_device,
                on_status=lambda s: self._gui_queue.put(("rec_status", s)),
                on_level=lambda l: self._gui_queue.put(("audio_level", l)),
            )
            self._recorder.start()
        except (RuntimeError, ValueError) as exc:
            messagebox.showerror("Recording Error", str(exc))
            return

        self._recording = True
        self._btn_record.configure(
            text="STOP", fg_color=C_GRAY_800, hover_color=C_GRAY_700,
            text_color=C_RED, border_width=1, border_color=C_GRAY_600,
        )
        self._dot.configure(text_color=C_RED)
        self._lbl_timer.configure(text_color=C_WHITE_PURE)
        self._tick_timer()
        self._set_ready("Recording")

    def _stop_recording(self) -> None:
        if not self._recorder:
            return
        self._recording = False
        self._btn_record.configure(
            text="RECORD", fg_color=C_WHITE_PURE, hover_color=C_GRAY_100,
            text_color=C_BLACK, border_width=0,
        )
        self._dot.configure(text_color=C_GRAY_600)
        self._lbl_timer.configure(text_color=C_GRAY_400)

        if self._timer_job:
            self.after_cancel(self._timer_job)
            self._timer_job = None

        self._set_busy("Processing audio...")

        def worker():
            try:
                wav_path = self._recorder.stop()
                self._wav_path = wav_path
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
            self._lbl_timer.configure(text=f"{m:02d}:{s:02d}")
        self._timer_job = self.after(500, self._tick_timer)

    # ── Transcription ─────────────────────────────────────────────────────────

    def _start_transcription(self, wav_path: str) -> None:
        whisper_model = self._combo_whisper.get()
        lang_key      = self._combo_language.get()
        whisper_lang  = WHISPER_LANG.get(lang_key, None)

        self._switch_tab("transcription")
        self._txt_transcription.configure(state="normal")
        self._txt_transcription.delete("1.0", "end")
        self._txt_transcription.configure(state="disabled")
        self._set_busy(f"Transcribing with {whisper_model}...")

        def worker():
            try:
                self._transcriber.change_model(whisper_model)
                segments = self._transcriber.transcribe(
                    wav_path, language=whisper_lang,
                    on_segment=lambda seg: self._gui_queue.put(("segment", seg)),
                    on_progress=lambda msg: self._gui_queue.put(("status", msg)),
                )
                self._segments = segments
                self._gui_queue.put(("transcription_done", segments))
            except Exception as exc:
                traceback.print_exc()
                self._gui_queue.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    # ── AI ────────────────────────────────────────────────────────────────────

    def _run_ai_processing(self) -> None:
        if not self._segments:
            messagebox.showwarning("No Transcript", "Record and transcribe first.")
            return
        model = self._combo_ollama.get()
        if not model or model in ("Checking...", "Ollama offline", "No models installed"):
            messagebox.showerror("Ollama Unavailable", "Run: ollama serve")
            return

        mode_key        = self._combo_mode.get()
        mode            = AI_MODES.get(mode_key, "summarize")
        lang_code       = LANGUAGES.get(self._combo_language.get(), "en")
        full_transcript = "\n".join(str(s) for s in self._segments)

        self._txt_summary.configure(state="normal")
        self._txt_summary.delete("1.0", "end")
        self._txt_summary.configure(state="disabled")

        self._summarizer.set_language(lang_code)
        self._switch_tab("summary")
        self._set_busy(f"Processing with {model}...")

        self._summarizer.process_async(
            transcription=full_transcript, model=model, mode=mode,
            on_token=lambda t: self._gui_queue.put(("summary_token", t)),
            on_done=lambda t: self._gui_queue.put(("summary_done", t)),
            on_error=lambda e: self._gui_queue.put(("error", e)),
        )

    # ── Export ────────────────────────────────────────────────────────────────

    def _export_markdown(self) -> None:
        if not self._segments and not self._summary_text:
            messagebox.showwarning("Nothing to export", "No transcript or summary available.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".md",
            filetypes=[("Markdown", "*.md"), ("All files", "*.*")],
            initialfile=f"meeting_{time.strftime('%Y%m%d_%H%M%S')}.md",
        )
        if not path:
            return
        lang_code = LANGUAGES.get(self._combo_language.get(), "en")
        try:
            out = export_to_file(
                segments=self._segments, summary=self._summary_text, output_path=path,
                device_name=self._combo_device.get(), whisper_model=self._combo_whisper.get(),
                ollama_model=self._combo_ollama.get(), language=lang_code,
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
        if event == "busy":
            self._set_busy(str(payload))
        elif event == "ready":
            self._set_ready(str(payload))
        elif event == "status":
            if self._loading_active:
                self._lbl_overlay_text.configure(text=str(payload))
            else:
                self._set_ready(str(payload))
        elif event == "audio_level":
            self._audio_level = float(payload)
            self._update_vu(self._audio_level)
        elif event == "recording_done":
            self._start_transcription(str(payload))
        elif event == "segment":
            self._append_segment(payload)
        elif event == "transcription_done":
            self._set_ready(f"Done — {len(payload)} segments")
        elif event == "summary_token":
            self._append_summary_token(str(payload))
        elif event == "summary_done":
            self._summary_text = str(payload)
            self._set_ready("Summary complete")
        elif event == "ollama_models":
            models, available = payload
            if available and models:
                self._combo_ollama.configure(values=models)
                self._combo_ollama.set(models[0])
                self._lbl_ollama_status.configure(
                    text=f"●  Ollama online ({len(models)})", text_color=C_GREEN)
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
        self._txt_transcription.configure(state="normal")
        self._txt_transcription.insert("end", seg.to_markdown_line() + "\n\n")
        self._txt_transcription.see("end")
        self._txt_transcription.configure(state="disabled")

    def _append_summary_token(self, token: str) -> None:
        self._txt_summary.configure(state="normal")
        self._txt_summary.insert("end", token)
        self._txt_summary.see("end")
        self._txt_summary.configure(state="disabled")

    def _update_vu(self, level: float) -> None:
        w = self._vu_canvas.winfo_width()
        h = self._vu_canvas.winfo_height()
        if w < 2:
            return
        self._vu_canvas.delete("all")
        self._vu_canvas.create_rectangle(0, 0, w, h, fill=C_GRAY_700, outline="")
        bar_w = int(w * min(level, 1.0))
        if bar_w > 0:
            color = C_WHITE_PURE if level < 0.7 else "#FFA500" if level < 0.9 else C_RED
            self._vu_canvas.create_rectangle(0, 0, bar_w, h, fill=color, outline="")

    def _on_close(self) -> None:
        if self._recording:
            self._stop_recording()
        self._summarizer.cancel()
        self.destroy()