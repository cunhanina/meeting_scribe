"""
audio/recorder.py
-----------------
Handles audio capture via sounddevice and native OS helpers:
- macOS ScreenCaptureKit (full system audio, single app, or single tab/window)
- Windows WASAPI Loopback (native system audio without virtual cables)
- Cross-platform virtual loopback devices (BlackHole, Stereo Mix, VB-Cable, Voicemeeter)

Supports three modes: SYSTEM_ONLY, MIC_ONLY, BOTH.
Resamples hardware sample rates to 16 kHz mono safely, supports pause/resume,
exposes live audio slices for real-time transcription, and saves WAV files.
"""

from datetime import datetime
from enum import Enum
import json
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional
import wave

import numpy as np
from scipy.signal import resample_poly
import sounddevice as sd


VIRTUAL_DEVICE_KEYWORDS = (
    "blackhole",
    "soundflower",
    "loopback",
    "vb-audio",
    "voicemeeter",
    "cable",
    "stereo mix",
    "what u hear",
    "wave out",
    "monitor of",
    "wasapi",
)


def is_virtual_device(name: str) -> bool:
    """Return True if the device name looks like a virtual loopback cable."""
    nl = name.lower()
    return any(kw in nl for kw in VIRTUAL_DEVICE_KEYWORDS)


def sanitize_filename(name: str) -> str:
    """
    Preserve the user's exact filename (spaces, casing, hyphens, accents)
    while stripping only characters illegal in macOS/Windows/Linux filenames.
    """
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", name).strip().strip(".")
    return cleaned


class AudioSource(Enum):
    MIC_ONLY    = "mic_only"
    SYSTEM_ONLY = "system_only"
    BOTH        = "both"


class AudioDevice:
    def __init__(
        self,
        index: int,
        name: str,
        channels: int,
        sample_rate: int,
        is_native_system: bool = False,
        is_virtual: bool = False,
        tap_args: Optional[list[str]] = None,
    ):
        self.index            = index
        self.name             = name
        self.channels         = channels
        self.sample_rate      = sample_rate
        self.is_native_system = is_native_system
        self.is_virtual       = is_virtual
        self.tap_args         = list(tap_args) if tap_args else []

    def __str__(self) -> str:
        return self.name


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_macos_audio_tap_path(auto_compile: bool = True) -> Optional[str]:
    """Return path to the compiled macOS ScreenCaptureKit tap executable if available."""
    if sys.platform != "darwin":
        return None

    root = _project_root()
    app_dir = os.path.join(root, "audio", "bin", "MeetingScribeAudioTap.app")
    app_bin = os.path.join(app_dir, "Contents", "MacOS", "macos_audio_tap")
    raw_bin = os.path.join(root, "audio", "bin", "macos_audio_tap")
    swift_src = os.path.join(root, "audio", "macos_audio_tap.swift")

    # Recompile if swift source is newer than binary and auto_compile is True
    src_newer = (
        os.path.isfile(swift_src)
        and os.path.isfile(app_bin)
        and os.path.getmtime(swift_src) > os.path.getmtime(app_bin)
    )

    if os.path.isfile(app_bin) and os.access(app_bin, os.X_OK) and not (auto_compile and src_newer):
        return app_bin
    if os.path.isfile(raw_bin) and os.access(raw_bin, os.X_OK) and not auto_compile:
        return raw_bin

    if auto_compile and os.path.isfile(swift_src) and shutil.which("swiftc"):
        macos_dir = os.path.join(app_dir, "Contents", "MacOS")
        os.makedirs(macos_dir, exist_ok=True)
        module_cache = os.path.join(tempfile.gettempdir(), "meeting_scribe_swift_cache")
        os.makedirs(module_cache, exist_ok=True)
        try:
            subprocess.run(
                [
                    "swiftc",
                    "-O",
                    "-parse-as-library",
                    "-module-cache-path",
                    module_cache,
                    swift_src,
                    "-o",
                    app_bin,
                    "-framework", "ScreenCaptureKit",
                    "-framework", "CoreMedia",
                    "-framework", "AVFoundation",
                    "-framework", "Foundation",
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
            plist_path = os.path.join(app_dir, "Contents", "Info.plist")
            with open(plist_path, "w", encoding="utf-8") as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                    '<plist version="1.0">\n<dict>\n'
                    '    <key>CFBundleExecutable</key>\n    <string>macos_audio_tap</string>\n'
                    '    <key>CFBundleIdentifier</key>\n    <string>com.ninacunha.meetingscribe.audiotap</string>\n'
                    '    <key>CFBundleName</key>\n    <string>MeetingScribeAudioTap</string>\n'
                    '    <key>CFBundlePackageType</key>\n    <string>APPL</string>\n'
                    '    <key>CFBundleShortVersionString</key>\n    <string>1.0</string>\n'
                    '    <key>LSUIElement</key>\n    <true/>\n'
                    '</dict>\n</plist>\n'
                )
            if shutil.which("codesign"):
                subprocess.run(
                    ["codesign", "--force", "--deep", "--sign", "-", app_dir],
                    check=False,
                    capture_output=True,
                )
            return app_bin
        except Exception as exc:
            print(f"[Recorder] Failed to compile macOS audio tap: {exc}")
            if os.path.isfile(app_bin):
                return app_bin
            return raw_bin if os.path.isfile(raw_bin) else None

    return app_bin if os.path.isfile(app_bin) else None


def _find_windows_csc() -> Optional[str]:
    if sys.platform != "win32":
        return None
    windir = os.environ.get("WINDIR", r"C:\Windows")
    candidates = [
        os.path.join(windir, "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe"),
        os.path.join(windir, "Microsoft.NET", "Framework", "v4.0.30319", "csc.exe"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return shutil.which("csc")


def get_windows_audio_tap_path(auto_compile: bool = True) -> Optional[str]:
    """Return path to the compiled Windows WASAPI loopback executable if available."""
    if sys.platform != "win32":
        return None

    root = _project_root()
    exe_path = os.path.join(root, "audio", "bin", "windows_audio_tap.exe")
    cs_src = os.path.join(root, "audio", "windows_audio_tap.cs")

    if os.path.isfile(exe_path):
        return exe_path

    csc = _find_windows_csc()
    if auto_compile and os.path.isfile(cs_src) and csc:
        os.makedirs(os.path.dirname(exe_path), exist_ok=True)
        try:
            subprocess.run(
                [csc, "/nologo", "/optimize+", f"/out:{exe_path}", cs_src],
                check=True,
                capture_output=True,
                timeout=30,
            )
            if os.path.isfile(exe_path):
                return exe_path
        except Exception as exc:
            print(f"[Recorder] Failed to compile Windows WASAPI tap: {exc}")

    return None


def get_native_audio_tap_path(auto_compile: bool = True) -> Optional[str]:
    if sys.platform == "darwin":
        return get_macos_audio_tap_path(auto_compile=auto_compile)
    if sys.platform == "win32":
        return get_windows_audio_tap_path(auto_compile=auto_compile)
    return None


def list_native_shareable_targets(tap_path: Optional[str]) -> list[AudioDevice]:
    """Query the native helper (--list) for running apps and open browser tabs/windows."""
    if not tap_path or not os.path.isfile(tap_path):
        return []
    devices: list[AudioDevice] = []
    try:
        res = subprocess.run(
            [tap_path, "--list"],
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        items = json.loads(res.stdout.strip())
        if not isinstance(items, list):
            return []
        for item in items:
            kind = str(item.get("kind", ""))
            target_id = str(item.get("id", ""))
            name = str(item.get("name", ""))
            if not kind or not target_id or not name:
                continue
            flag = "--app" if kind == "app" else "--window"
            devices.append(
                AudioDevice(
                    index=-1,
                    name=name,
                    channels=1,
                    sample_rate=16_000,
                    is_native_system=True,
                    is_virtual=True,
                    tap_args=[flag, target_id],
                )
            )
    except Exception:
        pass
    return devices


def list_input_devices() -> list[AudioDevice]:
    """List all sounddevice input devices."""
    devices: list[AudioDevice] = []
    try:
        device_list = sd.query_devices()
        for idx, dev in enumerate(device_list):
            if dev["max_input_channels"] > 0:
                name = dev["name"]
                devices.append(
                    AudioDevice(
                        index=idx,
                        name=name,
                        channels=min(int(dev["max_input_channels"]), 2),
                        sample_rate=int(dev["default_samplerate"]),
                        is_native_system=False,
                        is_virtual=is_virtual_device(name),
                    )
                )
    except Exception as e:
        print(f"[Recorder] Device enumeration error: {e}")
    return devices


def list_system_devices(auto_compile_native: bool = False) -> list[AudioDevice]:
    """
    List devices suitable for capturing system/PC audio, individual apps, or tabs/windows.
    On macOS, includes native ScreenCaptureKit (Full System, per-App, and per-Tab/Window).
    On Windows, includes native WASAPI Loopback + open windows + virtual loopback cables.
    """
    system_devs: list[AudioDevice] = []
    if sys.platform == "darwin":
        tap_path = get_macos_audio_tap_path(auto_compile=auto_compile_native)
        swift_exists = os.path.isfile(os.path.join(_project_root(), "audio", "macos_audio_tap.swift"))
        if tap_path or (swift_exists and shutil.which("swiftc")):
            system_devs.append(
                AudioDevice(
                    index=-1,
                    name="macOS System Audio (Native)",
                    channels=1,
                    sample_rate=16_000,
                    is_native_system=True,
                    is_virtual=True,
                    tap_args=[],
                )
            )
            if tap_path:
                system_devs.extend(list_native_shareable_targets(tap_path))
    elif sys.platform == "win32":
        tap_path = get_windows_audio_tap_path(auto_compile=auto_compile_native)
        cs_exists = os.path.isfile(os.path.join(_project_root(), "audio", "windows_audio_tap.cs"))
        if tap_path or (cs_exists and _find_windows_csc()):
            system_devs.append(
                AudioDevice(
                    index=-1,
                    name="Windows System Audio (Native WASAPI)",
                    channels=1,
                    sample_rate=16_000,
                    is_native_system=True,
                    is_virtual=True,
                    tap_args=[],
                )
            )
            if tap_path:
                system_devs.extend(list_native_shareable_targets(tap_path))

    for dev in list_input_devices():
        if dev.is_virtual:
            system_devs.append(dev)
    return system_devs


def list_mic_devices() -> list[AudioDevice]:
    """List physical microphone input devices (excluding virtual loopback cables)."""
    all_devs = list_input_devices()
    mics = [d for d in all_devs if not d.is_virtual]
    return mics if mics else all_devs


def resample_to_16k(mono_int16: np.ndarray, orig_sr: int) -> np.ndarray:
    """Resample a (N, 1) int16 mono array from orig_sr to 16,000 Hz."""
    target_sr = 16_000
    if orig_sr == target_sr or len(mono_int16) == 0:
        return mono_int16.reshape(-1, 1)

    gcd = math.gcd(target_sr, orig_sr)
    up = target_sr // gcd
    down = orig_sr // gcd
    float_audio = mono_int16.reshape(-1).astype(np.float32)
    resampled = resample_poly(float_audio, up, down)
    clipped = np.clip(resampled, -32768.0, 32767.0).astype(np.int16)
    return clipped.reshape(-1, 1)


class AudioRecorder:
    SAMPLE_RATE   = 16_000
    DTYPE         = "int16"
    CHUNK_SECONDS = 0.1

    def __init__(
        self,
        source: AudioSource = AudioSource.MIC_ONLY,
        device: Optional[AudioDevice] = None,
        mic_device: Optional[AudioDevice] = None,
        recordings_dir: str = "recordings",
        title: str = "",
        on_status: Optional[Callable[[str], None]] = None,
        on_level:  Optional[Callable[[float], None]] = None,
    ):
        if source == AudioSource.MIC_ONLY and mic_device is None:
            raise ValueError("MIC_ONLY mode requires mic_device.")
        if source == AudioSource.SYSTEM_ONLY and device is None:
            raise ValueError("SYSTEM_ONLY mode requires a system audio device.")
        if source == AudioSource.BOTH and (device is None or mic_device is None):
            raise ValueError("BOTH mode requires both system device and mic_device.")

        self._source         = source
        self._device         = device
        self._mic_device     = mic_device
        self._recordings_dir = recordings_dir
        self._title          = title.strip()
        self._on_status      = on_status or (lambda _: None)
        self._on_level       = on_level  or (lambda _: None)

        self._primary_q: queue.Queue[Optional[np.ndarray]] = queue.Queue()
        self._mic_q:     queue.Queue[Optional[np.ndarray]] = queue.Queue()
        self._write_q:   queue.Queue[Optional[np.ndarray]] = queue.Queue()

        self._chunks_lock = threading.Lock()
        self._recorded_chunks: list[np.ndarray] = []
        self._total_samples: int = 0

        self._wav_path: Optional[str] = None
        self._streams:  list[sd.InputStream] = []
        self._native_proc: Optional[subprocess.Popen] = None
        self._threads:  list[threading.Thread] = []
        self._running   = False
        self._paused    = threading.Event()
        self._stopped_event = threading.Event()
        self._stopped_event.set()

        self._start_time      = 0.0
        self._pause_started   = 0.0
        self._paused_duration = 0.0

    def start(self) -> None:
        if self._running:
            return

        os.makedirs(self._recordings_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
        clean_title = sanitize_filename(self._title)
        if clean_title:
            candidate = os.path.join(self._recordings_dir, f"{clean_title}.wav")
            if os.path.exists(candidate):
                candidate = os.path.join(self._recordings_dir, f"{clean_title} ({stamp}).wav")
            self._wav_path = os.path.abspath(candidate)
        else:
            self._wav_path = os.path.abspath(
                os.path.join(self._recordings_dir, f"Recording {stamp}.wav")
            )

        with self._chunks_lock:
            self._recorded_chunks.clear()
            self._total_samples = 0

        self._running         = True
        self._paused.clear()
        self._stopped_event.clear()
        self._start_time      = time.time()
        self._pause_started   = 0.0
        self._paused_duration = 0.0

        wt = threading.Thread(target=self._write_worker, daemon=True)
        wt.start()
        self._threads.append(wt)

        if self._source == AudioSource.BOTH:
            mt = threading.Thread(target=self._mixer_worker, daemon=True)
            mt.start()
            self._threads.append(mt)

        errors = []

        if self._source in (AudioSource.SYSTEM_ONLY, AudioSource.BOTH):
            assert self._device is not None
            try:
                if self._device.is_native_system:
                    self._start_native_system_stream(self._primary_q, self._device.tap_args)
                else:
                    s = self._open_stream(self._device, self._primary_q)
                    self._streams.append(s)
            except Exception as exc:
                errors.append(f"System Audio: {exc}")

        if self._source in (AudioSource.MIC_ONLY, AudioSource.BOTH):
            assert self._mic_device is not None
            dest = self._mic_q if self._source == AudioSource.BOTH else self._primary_q
            try:
                s = self._open_stream(self._mic_device, dest)
                self._streams.append(s)
            except Exception as exc:
                errors.append(f"Microphone: {exc}")

        if errors:
            self._cleanup_on_error()
            raise RuntimeError("Failed to open audio device(s):\n" + "\n".join(errors))

        self._on_status("recording")

    def get_audio_slice(self, start_sample: int = 0) -> tuple[np.ndarray, int]:
        """
        Return (audio_1d_int16_from_start_sample, total_samples_recorded)
        for real-time live transcription while recording is active.
        Only concatenates the trailing chunks needed to cover [start_sample, total).
        """
        start_sample = max(0, start_sample)
        with self._chunks_lock:
            total = self._total_samples
            if not self._recorded_chunks or start_sample >= total:
                return np.empty((0,), dtype=np.int16), total
            needed = total - start_sample
            tail_chunks: list[np.ndarray] = []
            collected = 0
            for chunk in reversed(self._recorded_chunks):
                tail_chunks.append(chunk)
                collected += len(chunk)
                if collected >= needed:
                    break
        tail_chunks.reverse()
        merged = np.concatenate(tail_chunks, axis=0).reshape(-1)
        return merged[len(merged) - needed :].copy(), total

    def wait_until_stopped(self, timeout: float = 10.0) -> bool:
        """Wait until stop() has finished flushing and closing the WAV file."""
        return self._stopped_event.wait(timeout=timeout)

    def pause(self) -> None:
        if self._running and not self._paused.is_set():
            self._paused.set()
            self._pause_started = time.time()
            self._on_level(0.0)
            self._on_status("paused")

    def resume(self) -> None:
        if self._running and self._paused.is_set():
            self._paused_duration += time.time() - self._pause_started
            self._paused.clear()
            self._on_status("recording")

    @property
    def is_paused(self) -> bool:
        return self._paused.is_set()

    def stop(self) -> str:
        if not self._running:
            raise RuntimeError("Recorder not running.")

        self._running = False
        self._paused.clear()

        self._stop_streams_and_procs()

        self._primary_q.put(None)
        self._mic_q.put(None)
        self._write_q.put(None)

        for t in self._threads:
            t.join(timeout=10)
        self._threads.clear()

        self._stopped_event.set()
        self._on_level(0.0)
        self._on_status("stopped")
        return self._wav_path  # type: ignore[return-value]

    @property
    def elapsed(self) -> float:
        if not self._running:
            return 0.0
        if self._paused.is_set():
            return max(0.0, self._pause_started - self._start_time - self._paused_duration)
        return max(0.0, time.time() - self._start_time - self._paused_duration)

    # ------------------------------------------------------------------ #
    # Private helpers                                                    #
    # ------------------------------------------------------------------ #

    def _cleanup_on_error(self) -> None:
        self._running = False
        self._stop_streams_and_procs()
        self._primary_q.put(None)
        self._mic_q.put(None)
        self._write_q.put(None)
        for t in self._threads:
            t.join(timeout=2)
        self._threads.clear()
        self._stopped_event.set()

    def _stop_streams_and_procs(self) -> None:
        for s in self._streams:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        self._streams.clear()

        if self._native_proc is not None:
            try:
                if sys.platform == "win32":
                    self._native_proc.terminate()
                else:
                    self._native_proc.send_signal(signal.SIGTERM)
                self._native_proc.wait(timeout=3)
            except Exception:
                try:
                    self._native_proc.kill()
                except Exception:
                    pass
            self._native_proc = None

    def _start_native_system_stream(
        self,
        dest_q: "queue.Queue[Optional[np.ndarray]]",
        tap_args: Optional[list[str]] = None,
    ) -> None:
        tap_bin = get_native_audio_tap_path(auto_compile=True)
        if not tap_bin:
            if sys.platform == "darwin":
                raise RuntimeError(
                    "Native macOS audio tap is not available. Run ./setup.sh or install BlackHole 2ch."
                )
            raise RuntimeError(
                "Native Windows WASAPI audio tap is not available. Run setup.bat or enable Stereo Mix."
            )

        cmd = [tap_bin] + (list(tap_args) if tap_args else [])
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        self._native_proc = proc

        ready_event = threading.Event()
        err_msg: list[str] = []

        def stderr_reader():
            assert proc.stderr is not None
            for raw_line in proc.stderr:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line == "READY":
                    ready_event.set()
                elif line.startswith("ERROR:"):
                    err_msg.append(line.removeprefix("ERROR:").strip())
                    ready_event.set()

        t_err = threading.Thread(target=stderr_reader, daemon=True)
        t_err.start()
        self._threads.append(t_err)

        ready_event.wait(timeout=4.0)
        if err_msg:
            if sys.platform == "darwin":
                raise RuntimeError(
                    f"{err_msg[0]}\n"
                    "Grant 'Screen & System Audio Recording' permission in "
                    "System Settings → Privacy & Security."
                )
            raise RuntimeError(err_msg[0])
        if proc.poll() is not None and not ready_event.is_set():
            raise RuntimeError("Native system audio capture exited unexpectedly.")

        chunk_bytes = int(self.SAMPLE_RATE * self.CHUNK_SECONDS) * 2  # int16 = 2 bytes

        def stdout_reader():
            assert proc.stdout is not None
            while self._running:
                data = proc.stdout.read(chunk_bytes)
                if not data:
                    break
                if self._paused.is_set():
                    continue
                usable = len(data) - (len(data) % 2)
                if usable > 0:
                    arr = np.frombuffer(data[:usable], dtype=np.int16).reshape(-1, 1).copy()
                    dest_q.put(arr)

        t_out = threading.Thread(target=stdout_reader, daemon=True)
        t_out.start()
        self._threads.append(t_out)

    def _open_stream(
        self,
        device: AudioDevice,
        dest_q: "queue.Queue[Optional[np.ndarray]]",
    ) -> sd.InputStream:
        dev_sr = device.sample_rate if device.sample_rate > 0 else self.SAMPLE_RATE
        blocksize = int(dev_sr * self.CHUNK_SECONDS)

        def callback(indata, frames, time_info, status):
            if status:
                print(f"[Recorder:{device.name}] {status}")
            if self._paused.is_set():
                return
            if indata.shape[1] > 1:
                mono = np.mean(indata.astype(np.float32), axis=1, keepdims=True).astype(np.int16)
            else:
                mono = indata.copy()
            if dev_sr != self.SAMPLE_RATE:
                mono = resample_to_16k(mono, dev_sr)
            dest_q.put(mono)

        stream = sd.InputStream(
            samplerate=dev_sr,
            channels=device.channels,
            dtype=self.DTYPE,
            device=device.index,
            blocksize=blocksize,
            callback=callback,
        )
        stream.start()
        return stream

    def _mixer_worker(self) -> None:
        """Combines system + mic queues into write_q while minimizing clock-drift gaps."""
        chunk_size = int(self.SAMPLE_RATE * self.CHUNK_SECONDS)
        empty_chunk = np.zeros((chunk_size, 1), dtype=np.int16)

        while True:
            if not self._running and self._primary_q.empty() and self._mic_q.empty():
                self._write_q.put(None)
                return

            try:
                primary = self._primary_q.get(timeout=0.25)
                if primary is None:
                    self._write_q.put(None)
                    return
            except queue.Empty:
                if not self._running:
                    self._write_q.put(None)
                    return
                if self._paused.is_set():
                    continue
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
                if self._paused.is_set():
                    continue
                mic = empty_chunk

            min_len = min(len(primary), len(mic))
            if min_len == 0:
                min_len = max(len(primary), len(mic))
                if len(primary) == 0:
                    primary = empty_chunk[:min_len]
                if len(mic) == 0:
                    mic = empty_chunk[:min_len]

            p = primary[:min_len].astype(np.int32)
            m = mic[:min_len].astype(np.int32)
            mixed = np.clip(p + m, -32768, 32767).astype(np.int16)
            self._write_q.put(mixed)

            rms = float(np.sqrt(np.mean(mixed.astype(np.float32) ** 2)))
            self._on_level(min(rms / 32768.0 * 20, 1.0))

    def _write_worker(self) -> None:
        """Reads from the active queue and writes 16 kHz mono PCM frames to WAV."""
        source_q = self._write_q if self._source == AudioSource.BOTH else self._primary_q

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
                    continue

                if chunk is None:
                    break
                wf.writeframes(chunk.tobytes())

                with self._chunks_lock:
                    self._recorded_chunks.append(chunk)
                    self._total_samples += len(chunk)

                if self._source != AudioSource.BOTH:
                    rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
                    self._on_level(min(rms / 32768.0 * 20, 1.0))
