"""
audio/recorder.py
-----------------
Handles audio capture via sounddevice.
Supports three modes: SYSTEM_ONLY, MIC_ONLY, BOTH.
Mixes multi-channel inputs to mono safely.
Saves debug_meeting_audio.wav locally.
"""

import threading
import queue
import wave
import os
import time
from enum import Enum
from typing import Callable, Optional

import numpy as np
import sounddevice as sd


class AudioSource(Enum):
    MIC_ONLY    = "mic_only"
    SYSTEM_ONLY = "system_only"
    BOTH        = "both"


class AudioDevice:
    def __init__(self, index: int, name: str, channels: int, sample_rate: float):
        self.index       = index
        self.name        = name
        self.channels    = channels
        self.sample_rate = sample_rate

    def __str__(self) -> str:
        return self.name


def list_input_devices() -> list[AudioDevice]:
    devices = []
    try:
        device_list = sd.query_devices()
        for idx, dev in enumerate(device_list):
            if dev["max_input_channels"] > 0:
                devices.append(
                    AudioDevice(
                        index=idx,
                        name=dev["name"],
                        channels=min(dev["max_input_channels"], 2),
                        sample_rate=int(dev["default_samplerate"]),
                    )
                )
    except Exception as e:
        print(f"[Recorder] Device enumeration error: {e}")
    return devices


class AudioRecorder:
    SAMPLE_RATE   = 16_000
    DTYPE         = "int16"
    CHUNK_SECONDS = 0.1

    def __init__(
        self,
        source: AudioSource = AudioSource.MIC_ONLY,
        device: Optional[AudioDevice] = None,
        mic_device: Optional[AudioDevice] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_level:  Optional[Callable[[float], None]] = None,
    ):
        if source == AudioSource.MIC_ONLY and mic_device is None:
            raise ValueError("MIC_ONLY mode requires mic_device.")
        if source == AudioSource.SYSTEM_ONLY and device is None:
            raise ValueError("SYSTEM_ONLY mode requires device (virtual cable).")
        if source == AudioSource.BOTH and (device is None or mic_device is None):
            raise ValueError("BOTH mode requires device and mic_device.")

        self._source     = source
        self._device     = device
        self._mic_device = mic_device
        self._on_status  = on_status or (lambda _: None)
        self._on_level   = on_level  or (lambda _: None)

        self._primary_q: queue.Queue[Optional[np.ndarray]] = queue.Queue()
        self._mic_q:     queue.Queue[Optional[np.ndarray]] = queue.Queue()
        self._write_q:   queue.Queue[Optional[np.ndarray]] = queue.Queue()

        self._wav_path: Optional[str] = None
        self._streams:  list[sd.InputStream] = []
        self._threads:  list[threading.Thread] = []
        self._running    = False
        self._start_time = 0.0

    def start(self) -> None:
        if self._running:
            return

        self._running    = True
        self._start_time = time.time()
        self._wav_path   = os.path.abspath("debug_meeting_audio.wav")

        wt = threading.Thread(target=self._write_worker, daemon=True)
        wt.start()
        self._threads.append(wt)

        if self._source == AudioSource.BOTH:
            mt = threading.Thread(target=self._mixer_worker, daemon=True)
            mt.start()
            self._threads.append(mt)

        errors = []

        if self._source in (AudioSource.SYSTEM_ONLY, AudioSource.BOTH):
            try:
                s = self._open_stream(self._device, self._primary_q)
                self._streams.append(s)
            except Exception as exc:
                errors.append(f"Sistema: {exc}")

        if self._source in (AudioSource.MIC_ONLY, AudioSource.BOTH):
            dest = self._mic_q if self._source == AudioSource.BOTH else self._primary_q
            try:
                s = self._open_stream(self._mic_device, dest)
                self._streams.append(s)
            except Exception as exc:
                errors.append(f"Microfone: {exc}")

        if errors:
            self._running = False
            self._primary_q.put(None)
            self._mic_q.put(None)
            self._write_q.put(None)
            raise RuntimeError("Erro ao abrir dispositivo(s):\n" + "\n".join(errors))

        self._on_status("recording")

    def stop(self) -> str:
        if not self._running:
            raise RuntimeError("Recorder not running.")

        self._running = False

        for s in self._streams:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        self._streams.clear()

        self._primary_q.put(None)
        self._mic_q.put(None)
        self._write_q.put(None)

        for t in self._threads:
            t.join(timeout=10)
        self._threads.clear()

        self._on_status("stopped")
        return self._wav_path  # type: ignore[return-value]

    @property
    def elapsed(self) -> float:
        if not self._running:
            return 0.0
        return time.time() - self._start_time

    # ------------------------------------------------------------------ #
    # Private helpers                                                    #
    # ------------------------------------------------------------------ #

    def _open_stream(
        self,
        device: AudioDevice,
        dest_q: "queue.Queue[Optional[np.ndarray]]",
    ) -> sd.InputStream:
        blocksize = int(self.SAMPLE_RATE * self.CHUNK_SECONDS)

        def callback(indata, frames, time_info, status):
            if status:
                print(f"[Recorder:{device.name}] {status}")
            if indata.shape[1] > 1:
                mono = np.mean(indata.astype(np.float32), axis=1, keepdims=True).astype(np.int16)
            else:
                mono = indata.copy()
            dest_q.put(mono)

        stream = sd.InputStream(
            samplerate=self.SAMPLE_RATE,
            channels=device.channels,
            dtype=self.DTYPE,
            device=device.index,
            blocksize=blocksize,
            callback=callback,
        )
        stream.start()
        return stream

    def _mixer_worker(self) -> None:
        """Combines system + mic queues → write_q safely with timeouts."""
        chunk_size = int(self.SAMPLE_RATE * self.CHUNK_SECONDS)
        empty_chunk = np.zeros((chunk_size, 1), dtype=np.int16)

        while True:
            try:
                primary = self._primary_q.get(timeout=0.25)
                if primary is None:
                    self._write_q.put(None)
                    return
            except queue.Empty:
                if not self._running:
                    self._write_q.put(None)
                    return
                primary = empty_chunk

            try:
                mic = self._mic_q.get(timeout=0.25)
                if mic is None:
                    self._write_q.put(None)
                    return
            except queue.Empty:
                if not self._running:
                    self._write_q.put(None)
                    return
                mic = empty_chunk

            min_len = min(len(primary), len(mic))
            if min_len == 0:
                min_len = max(len(primary), len(mic))
                if len(primary) == 0: primary = empty_chunk[:min_len]
                if len(mic) == 0: mic = empty_chunk[:min_len]

            p = primary[:min_len].astype(np.int32)
            m = mic[:min_len].astype(np.int32)
            mixed = np.clip(p + m, -32768, 32767).astype(np.int16)
            self._write_q.put(mixed)

            rms = float(np.sqrt(np.mean(mixed.astype(np.float32) ** 2)))
            self._on_level(min(rms / 32768.0 * 20, 1.0))

    def _write_worker(self) -> None:
        """Reads from queues safely with timeouts to prevent dropping timeline data."""
        source_q = self._write_q if self._source == AudioSource.BOTH else self._primary_q
        chunk_size = int(self.SAMPLE_RATE * self.CHUNK_SECONDS)
        empty_chunk = np.zeros((chunk_size, 1), dtype=np.int16)

        with wave.open(self._wav_path, "wb") as wf:  # type: ignore[arg-type]
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.SAMPLE_RATE)

            while True:
                try:
                    chunk = source_q.get(timeout=0.25)
                except queue.Empty:
                    if not self._running:
                        break
                    chunk = empty_chunk

                if chunk is None:
                    break
                wf.writeframes(chunk.tobytes())

                if self._source != AudioSource.BOTH:
                    rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
                    self._on_level(min(rms / 32768.0 * 20, 1.0))