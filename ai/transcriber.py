"""
ai/transcriber.py
-----------------
Wraps faster-whisper for local ASR.
Optimized for raw output, bypassing aggressive hallucination filters while safely skipping dead silence.
"""

import threading
from typing import Callable, Optional

_WhisperModel = None

def _get_model_class():
    global _WhisperModel
    if _WhisperModel is None:
        from faster_whisper import WhisperModel  # type: ignore
        _WhisperModel = WhisperModel
    return _WhisperModel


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
        device: str = "cpu",
        compute_type: str = "int8",
    ):
        self._model_size   = model_size
        self._language     = language
        self._device       = device
        self._compute_type = compute_type
        self._model        = None
        self._lock         = threading.Lock()

    def load_model(self, on_progress: Optional[Callable[[str], None]] = None) -> None:
        cb = on_progress or (lambda _: None)
        cb(f"Carregando modelo Whisper '{self._model_size}'...")
        try:
            WhisperModel = _get_model_class()
            with self._lock:
                self._model = WhisperModel(
                    self._model_size,
                    device=self._device,
                    compute_type=self._compute_type,
                )
            cb(f"Modelo '{self._model_size}' pronto.")
        except Exception as exc:
            raise RuntimeError(f"Falha ao carregar modelo Whisper: {exc}") from exc

    def transcribe(
        self,
        wav_path: str,
        language: Optional[str] = None,
        on_segment: Optional[Callable[[TranscriptionSegment], None]] = None,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> list[TranscriptionSegment]:

        if self._model is None:
            self.load_model(on_progress)

        cb_seg  = on_segment  or (lambda _: None)
        cb_prog = on_progress or (lambda _: None)

        cb_prog("Transcrevendo áudio...")
        segments_out: list[TranscriptionSegment] = []

        try:
            with self._lock:
                lang_to_use = language or self._language

                segments, info = self._model.transcribe(  # type: ignore[union-attr]
                    wav_path,
                    language=lang_to_use,           
                    beam_size=5,
                    best_of=5,                      
                    patience=1.0,
                    
                    # --- THE FIXES ---
                    # Removed initial_prompt completely so it stops bleeding into the text
                    condition_on_previous_text=False, 
                    
                    # Re-enable VAD to skip the intro silence, but make it very forgiving
                    vad_filter=True,                 
                    vad_parameters={
                        "min_silence_duration_ms": 2000, # Only cuts if there is 2 full seconds of dead silence
                        "speech_pad_ms": 500,            # Leaves a 0.5s buffer around speech so words aren't chopped
                    },
                    
                    # Balanced thresholds: won't drop quiet speech, but won't hallucinate on pure noise
                    no_speech_threshold=0.6,         
                    log_prob_threshold=-1.0,          
                    compression_ratio_threshold=2.8,  
                    
                    word_timestamps=False,
                )

            detected_lang = info.language if lang_to_use is None else lang_to_use
            cb_prog(f"Idioma detectado: {detected_lang.upper()}")

            for seg in segments:
                segment = TranscriptionSegment(start=seg.start, end=seg.end, text=seg.text)
                segments_out.append(segment)
                cb_seg(segment)

            cb_prog(f"Transcrição concluída — {len(segments_out)} segmentos.")
            return segments_out

        except Exception as exc:
            raise RuntimeError(f"Erro na transcrição: {exc}") from exc

    def change_model(self, model_size: str) -> None:
        with self._lock:
            if self._model_size != model_size:
                self._model_size = model_size
                self._model      = None