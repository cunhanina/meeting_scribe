import threading
from types import SimpleNamespace

from ai.transcriber import Transcriber, TranscriptionSegment


def test_segment_formatting():
    seg = TranscriptionSegment(start=65.2, end=70.0, text="  Hello world  ")
    assert seg.text == "Hello world"
    assert seg.format_timestamp(65.2) == "01:05"
    assert seg.format_timestamp(3661.0) == "01:01:01"
    assert seg.to_markdown_line() == "**[01:05]** Hello world"

    seg_spk = TranscriptionSegment(start=5.0, end=8.0, text="Hi", speaker="Prof")
    assert seg_spk.to_markdown_line() == "**[00:05] Prof:** Hi"


def test_transcriber_cancel_and_model_switch():
    t = Transcriber(model_size="small")

    class FakeModel:
        def transcribe(self, path, **kwargs):
            segs = [
                SimpleNamespace(start=0.0, end=1.0, text="First"),
                SimpleNamespace(start=1.0, end=2.0, text="Second"),
                SimpleNamespace(start=2.0, end=3.0, text="Third"),
            ]
            info = SimpleNamespace(language="en")
            return iter(segs), info

    t._model = FakeModel()
    cancel = threading.Event()
    collected = []

    def on_seg(s):
        collected.append(s)
        cancel.set()

    out = t.transcribe("dummy.wav", on_segment=on_seg, cancel_event=cancel)
    assert len(out) == 1
    assert out[0].text == "First"

    t.change_model("medium")
    assert t._model is None
    assert t._model_size == "medium"
