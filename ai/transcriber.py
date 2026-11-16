"""
ai/transcriber.py
-----------------
Wraps faster-whisper for local ASR (file batch + real-time live buffer streaming).
Automatically uses Apple Silicon MPS or NVIDIA CUDA when available (falling back to CPU int8),
loads cached models offline-first to avoid unnecessary HuggingFace Hub network requests,
and suppresses noisy CTranslate2 / HF Hub warnings.
"""

import logging
import os
import platform
import sys
import threading
from typing import Callable, Optional
import warnings

import numpy as np

# Suppress CTranslate2 and HuggingFace Hub noisy warnings before library import
os.environ.setdefault("CT2_VERBOSE", "-1")
os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
warnings.filterwarnings("ignore", message=".*unauthenticated requests.*")
warnings.filterwarnings("ignore", message=".*HF_TOKEN.*")
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)
logging.getLogger("httpx").setLevel(logging.ERROR)
logging.getLogger("httpcore").setLevel(logging.ERROR)

_WhisperModel = None


def _get_model_class():
    global _WhisperModel
    if _WhisperModel is None:
        try:
            import ctranslate2  # type: ignore
            if hasattr(ctranslate2, "set_log_level"):
                ctranslate2.set_log_level(logging.ERROR)
        except Exception:
            pass
        from faster_whisper import WhisperModel  # type: ignore
        _WhisperModel = WhisperModel
    return _WhisperModel


def _detect_best_device(requested_device: str, requested_compute: str) -> list[tuple[str, str]]:
    """
    Return an ordered list of (device, compute_type) candidates to try.
    Supports Apple Silicon MPS, NVIDIA CUDA (Windows/Linux), and CPU int8 fallback.
    """
    if requested_device not in ("auto", ""):
        candidates = [(requested_device, requested_compute)]
        if requested_device != "cpu":
            candidates.append(("cpu", "int8"))
        return candidates

    candidates: list[tuple[str, str]] = []
    if sys.platform == "darwin" and platform.machine() == "arm64":
        candidates.append(("mps", "default"))
    else:
        try:
            import ctranslate2  # type: ignore
            if hasattr(ctranslate2, "get_cuda_device_count") and ctranslate2.get_cuda_device_count() > 0:
                candidates.append(("cuda", "float16"))
                candidates.append(("cuda", "int8"))
        except Exception:
            pass

    candidates.append(("cpu", "int8"))
    return candidates


class TranscriptionSegment:
    def __init__(self, start: float, end: float, text: str, speaker: str = ""):
        self.start   = start
        self.end     = end
        self.text    = text.strip()
        self.speaker = speaker

    def format_timestamp(self, seconds: float) -> str:
        m, s = divmod(int(seconds), 60)
        h, m = divmod(m, 60)
        if h:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    def to_markdown_line(self) -> str:
        ts = self.format_timestamp(self.start)
        if self.speaker:
            return f"**[{ts}] {self.speaker}:** {self.text}"
        return f"**[{ts}]** {self.text}"

    def __str__(self) -> str:
        return f"[{self.format_timestamp(self.start)}] {self.text}"


class Transcriber:
    SUPPORTED_MODELS = ["tiny", "base", "small", "medium", "large-v2", "large-v3"]

    def __init__(
        self,
        model_size: str = "small",
        language: Optional[str] = None,
        device: str = "auto",
        compute_type: str = "int8",
    ):
        self._model_size    = model_size
        self._language      = language
        self._device        = device
        self._compute_type  = compute_type
        self._active_device = "cpu"
        self._model         = None
        self._lock          = threading.Lock()

    @property
    def active_device(self) -> str:
        return self._active_device

    def _instantiate_model(self, WhisperModel, dev: str, comp: str):
        """
        Try local cache first to avoid unnecessary HF Hub network requests.
        If initialization fails due to an unsupported device or compute_type,
        re-raise immediately without making a redundant network request.
        """
        try:
            return WhisperModel(
                self._model_size,
                device=dev,
                compute_type=comp,
                local_files_only=True,
            )
        except ValueError:
            raise
        except Exception as exc:
            msg = str(exc).lower()
            if "device" in msg or "compute" in msg or "unsupported" in msg or "backend" in msg:
                raise
            return WhisperModel(
                self._model_size,
                device=dev,
                compute_type=comp,
                local_files_only=False,
            )

    def load_model(self, on_progress: Optional[Callable[[str], None]] = None) -> None:
        cb = on_progress or (lambda _: None)
        cb(f"Loading Whisper model '{self._model_size}'...")
        try:
            WhisperModel = _get_model_class()
            candidates = _detect_best_device(self._device, self._compute_type)
            last_exc: Optional[Exception] = None
            with self._lock:
                for dev, comp in candidates:
                    try:
                        self._model = self._instantiate_model(WhisperModel, dev, comp)
                        self._active_device = dev
                        break
                    except Exception as exc:
                        last_exc = exc
                        self._model = None
                if self._model is None and last_exc is not None:
                    raise last_exc
            cb(f"Model '{self._model_size}' ready ({self._active_device.upper()}).")
        except Exception as exc:
            raise RuntimeError(f"Failed to load Whisper model: {exc}") from exc

    def _fallback_to_cpu_locked(self) -> None:
        WhisperModel = _get_model_class()
        self._model = self._instantiate_model(WhisperModel, "cpu", "int8")
        self._active_device = "cpu"

    def transcribe(
        self,
        audio_path: str,
        language: Optional[str] = None,
        on_segment: Optional[Callable[[TranscriptionSegment], None]] = None,
        on_progress: Optional[Callable[[str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> list[TranscriptionSegment]:

        if self._model is None:
            self.load_model(on_progress)

        cb_seg  = on_segment  or (lambda _: None)
        cb_prog = on_progress or (lambda _: None)

        cb_prog("Transcribing audio...")
        segments_out: list[TranscriptionSegment] = []

        try:
            with self._lock:
                lang_to_use = language or self._language
                try:
                    segments, info = self._model.transcribe(  # type: ignore[union-attr]
                        audio_path,
                        language=lang_to_use,
                        beam_size=5,
                        best_of=5,
                        patience=1.0,
                        condition_on_previous_text=False,
                        vad_filter=True,
                        vad_parameters={
                            "min_silence_duration_ms": 2000,
                            "speech_pad_ms": 500,
                        },
                        no_speech_threshold=0.6,
                        log_prob_threshold=-1.0,
                        compression_ratio_threshold=2.8,
                        word_timestamps=False,
                    )
                    detected_lang = info.language if lang_to_use is None else lang_to_use
                    cb_prog(f"Detected language: {detected_lang.upper()}")

                    for seg in segments:
                        if cancel_event is not None and cancel_event.is_set():
                            cb_prog(f"Transcription cancelled — {len(segments_out)} segments.")
                            break
                        text = seg.text.strip()
                        if not text:
                            continue
                        segment = TranscriptionSegment(start=seg.start, end=seg.end, text=text)
                        segments_out.append(segment)
                        cb_seg(segment)
                except Exception:
                    if self._active_device != "cpu":
                        self._fallback_to_cpu_locked()
                        segments_out.clear()
                        segments, info = self._model.transcribe(  # type: ignore[union-attr]
                            audio_path,
                            language=lang_to_use,
                            beam_size=5,
                            best_of=5,
                            patience=1.0,
                            condition_on_previous_text=False,
                            vad_filter=True,
                            vad_parameters={
                                "min_silence_duration_ms": 2000,
                                "speech_pad_ms": 500,
                            },
                            no_speech_threshold=0.6,
                            log_prob_threshold=-1.0,
                            compression_ratio_threshold=2.8,
                            word_timestamps=False,
                        )
                        for seg in segments:
                            if cancel_event is not None and cancel_event.is_set():
                                break
                            text = seg.text.strip()
                            if not text:
                                continue
                            segment = TranscriptionSegment(start=seg.start, end=seg.end, text=text)
                            segments_out.append(segment)
                            cb_seg(segment)
                    else:
                        raise

            if cancel_event is None or not cancel_event.is_set():
                cb_prog(f"Transcription complete — {len(segments_out)} segments.")
            return segments_out

        except Exception as exc:
            raise RuntimeError(f"Transcription error: {exc}") from exc

    def transcribe_buffer(
        self,
        audio_int16: np.ndarray,
        time_offset: float = 0.0,
        language: Optional[str] = None,
    ) -> list[TranscriptionSegment]:
        """
        Transcribe an in-memory 16 kHz mono int16 PCM slice for real-time live streaming.
        Returns segments with timestamps shifted by `time_offset`.
        """
        if len(audio_int16) == 0:
            return []

        if self._model is None:
            self.load_model()

        audio_f32 = audio_int16.reshape(-1).astype(np.float32) / 32768.0
        # Skip pure silence fast before invoking Whisper
        rms = float(np.sqrt(np.mean(audio_f32 ** 2)))
        if rms < 0.0015:
            return []

        segments_out: list[TranscriptionSegment] = []
        lang_to_use = language or self._language

        with self._lock:
            for attempt in range(2):
                try:
                    segments, _ = self._model.transcribe(  # type: ignore[union-attr]
                        audio_f32,
                        language=lang_to_use,
                        beam_size=3,
                        best_of=3,
                        patience=1.0,
                        condition_on_previous_text=False,
                        vad_filter=True,
                        vad_parameters={
                            "min_silence_duration_ms": 600,
                            "speech_pad_ms": 250,
                        },
                        no_speech_threshold=0.6,
                        log_prob_threshold=-1.0,
                        compression_ratio_threshold=2.6,
                        word_timestamps=False,
                    )
                    for seg in segments:
                        text = seg.text.strip()
                        if text:
                            segments_out.append(
                                TranscriptionSegment(
                                    start=time_offset + seg.start,
                                    end=time_offset + seg.end,
                                    text=text,
                                )
                            )
                    break
                except Exception:
                    if attempt == 0 and self._active_device != "cpu":
                        self._fallback_to_cpu_locked()
                        segments_out.clear()
                    else:
                        return []

        return segments_out

    def change_model(self, model_size: str) -> None:
        with self._lock:
            if self._model_size != model_size:
                self._model_size = model_size
                self._model      = None
