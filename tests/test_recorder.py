import numpy as np
import pytest

from audio.recorder import (
    AudioDevice,
    AudioRecorder,
    AudioSource,
    is_virtual_device,
    resample_to_16k,
)


def test_is_virtual_device():
    assert is_virtual_device("BlackHole 2ch")
    assert is_virtual_device("VB-Audio Virtual Cable")
    assert is_virtual_device("Stereo Mix (Realtek)")
    assert is_virtual_device("Soundflower (2ch)")
    assert not is_virtual_device("MacBook Pro Microphone")
    assert not is_virtual_device("AirPods Pro")


def test_resample_to_16k_identity():
    samples = np.arange(1600, dtype=np.int16).reshape(-1, 1)
    out = resample_to_16k(samples, 16_000)
    assert out.shape == (1600, 1)
    assert np.array_equal(out, samples)


def test_resample_to_16k_from_48k():
    # 0.1s at 48kHz -> 4800 samples -> should resample to 1600 samples at 16kHz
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
