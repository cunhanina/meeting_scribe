import json
from types import SimpleNamespace
import numpy as np
import pytest

from audio.recorder import (
    AudioDevice,
    AudioRecorder,
    AudioSource,
    is_virtual_device,
    list_native_shareable_targets,
    resample_to_16k,
    sanitize_filename,
)


def test_is_virtual_device():
    assert is_virtual_device("BlackHole 2ch")
    assert is_virtual_device("VB-Audio Virtual Cable")
    assert is_virtual_device("Stereo Mix (Realtek)")
    assert is_virtual_device("Voicemeeter Out B1")
    assert is_virtual_device("Soundflower (2ch)")
    assert not is_virtual_device("MacBook Pro Microphone")
    assert not is_virtual_device("AirPods Pro")


def test_sanitize_filename_preserves_user_input():
    assert sanitize_filename("CS101 - Lecture 4") == "CS101 - Lecture 4"
    assert sanitize_filename("Reunião de Cálculo: Parte 2/3?") == "Reunião de Cálculo Parte 23"


def test_list_native_shareable_targets(tmp_path, monkeypatch):
    fake_tap = tmp_path / "fake_tap"
    fake_tap.write_text("", encoding="utf-8")
    payload = [
        {
            "kind": "app",
            "id": "com.apple.Safari",
            "name": "App: Safari",
            "appName": "Safari",
            "windowTitle": "",
        },
        {
            "kind": "window",
            "id": "4821",
            "name": "Tab/Window: Safari — CS101 Lecture",
            "appName": "Safari",
            "windowTitle": "CS101 Lecture",
        },
    ]

    def fake_run(*args, **kwargs):
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload))

    monkeypatch.setattr("subprocess.run", fake_run)
    targets = list_native_shareable_targets(str(fake_tap))
    assert len(targets) == 2
    assert targets[0].name == "App: Safari"
    assert targets[0].tap_args == ["--app", "com.apple.Safari"]
    assert targets[1].name == "Tab/Window: Safari — CS101 Lecture"
    assert targets[1].tap_args == ["--window", "4821"]


def test_get_audio_slice_live_buffer():
    mic = AudioDevice(index=0, name="Mic", channels=1, sample_rate=16_000)
    rec = AudioRecorder(source=AudioSource.MIC_ONLY, mic_device=mic)
    chunk1 = np.arange(1600, dtype=np.int16).reshape(-1, 1)
    chunk2 = np.arange(1600, 3200, dtype=np.int16).reshape(-1, 1)
    with rec._chunks_lock:
        rec._recorded_chunks.extend([chunk1, chunk2])
        rec._total_samples = 3200

    sliced, total = rec.get_audio_slice(1000)
    assert total == 3200
    assert len(sliced) == 2200
    assert sliced[0] == 1000
    assert sliced[-1] == 3199


def test_resample_to_16k_identity():
    samples = np.arange(1600, dtype=np.int16).reshape(-1, 1)
    out = resample_to_16k(samples, 16_000)
    assert out.shape == (1600, 1)
    assert np.array_equal(out, samples)


def test_resample_to_16k_from_48k():
    t = np.linspace(0, 0.1, 4800, endpoint=False)
    sine = (np.sin(2 * np.pi * 440 * t) * 10000).astype(np.int16).reshape(-1, 1)
    out = resample_to_16k(sine, 48_000)
    assert out.shape == (1600, 1)
    assert out.dtype == np.int16


def test_recorder_validation_errors():
    dev = AudioDevice(index=0, name="Mic", channels=1, sample_rate=16_000)
    with pytest.raises(ValueError):
        AudioRecorder(source=AudioSource.MIC_ONLY, mic_device=None)
    with pytest.raises(ValueError):
        AudioRecorder(source=AudioSource.SYSTEM_ONLY, device=None)
    with pytest.raises(ValueError):
        AudioRecorder(source=AudioSource.BOTH, device=dev, mic_device=None)
