import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.speech_to_text import MIN_AUDIO_BYTES, Transcriber, TranscriptionError

PCM = b"\x10\x00" * (MIN_AUDIO_BYTES)


class _Result:
    def __init__(self, text): self.text = text


class FakeClient:
    def __init__(self, text="open youtube", exc=None):
        self.calls, self._text, self._exc = [], text, exc
        self.audio = self
        self.transcriptions = self

    def create(self, **kw):
        self.calls.append(kw)
        if self._exc:
            raise self._exc
        return _Result(self._text)


class RateLimitError(Exception):
    status_code = 429


class AuthenticationError(Exception):
    status_code = 401


class APIConnectionError(Exception):
    pass


def _msg(client):
    try:
        Transcriber(client=client).transcribe(PCM)
    except TranscriptionError as e:
        return str(e)
    return ""


def test_success_sends_wav():
    c = FakeClient("  Open YouTube. ")
    assert Transcriber(client=c).transcribe(PCM) == "Open YouTube."
    name, data = c.calls[0]["file"]
    assert data[:4] == b"RIFF"


def test_empty_or_tiny_audio_never_sent():
    c = FakeClient()
    for bad in (None, b"", b"\x00\x00" * 10):
        try:
            Transcriber(client=c).transcribe(bad)
            assert False
        except TranscriptionError:
            pass
    assert c.calls == []


def test_blank_transcript_is_an_error():
    assert "again" in _msg(FakeClient(text="   "))


def test_error_mapping():
    assert "rate limit" in _msg(FakeClient(exc=RateLimitError()))
    assert "key" in _msg(FakeClient(exc=AuthenticationError()))
    assert "internet" in _msg(FakeClient(exc=APIConnectionError()))


def test_missing_key_message():
    try:
        Transcriber(api_key="").transcribe(PCM)
        assert False
    except TranscriptionError as e:
        assert "key" in str(e)
