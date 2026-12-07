"""Tests for experimental VoiceService (ctx.voice) wrapping optional voice_io."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from animas import Context

from magirunes.experimental.voice import VoiceService, apply
from magirunes.experimental.voice.service import _load_voice_io_module


class _FakeSyncStt:
    def transcribe_bytes(self, data: bytes) -> Any:
        return SimpleNamespace(text=f"sync:{len(data)}")


class _FakeAsyncStt:
    async def atranscribe_bytes(self, data: bytes) -> Any:
        return SimpleNamespace(text=f"async:{len(data)}")


class _FakeSyncTts:
    def __init__(self, voice: str = "juno", weights: str = "") -> None:
        self.voice = voice
        self.weights = weights

    def synthesize_wav_bytes(self, text: str) -> bytes:
        return f"WAV:{self.voice}:{text}".encode()


class _FakeAsyncTts:
    async def asynthesize_wav_bytes(self, text: str) -> bytes:
        return f"AWAV:{text}".encode()


@pytest.mark.asyncio
async def test_voice_service_missing_partial_and_ready_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Default loader when voice_io is absent vs present
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: None)
    assert _load_voice_io_module() is None
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: object())
    monkeypatch.setattr("importlib.import_module", lambda name: f"mod:{name}")
    assert _load_voice_io_module() == "mod:voice_io"

    # 1. Missing voice_io completely
    ctx = Context()
    await apply(ctx, module_loader=lambda: None)
    svc: VoiceService = ctx.voice
    st = svc.status()
    assert st["available"] is False
    assert st["sttAvailable"] is False
    assert st["ttsAvailable"] is False
    with pytest.raises(RuntimeError, match="SpeechToText is unavailable"):
        await svc.transcribe_bytes(b"abc")
    with pytest.raises(RuntimeError, match="weights are unavailable"):
        await svc.synthesize_wav_bytes("hi")
    with pytest.raises(ValueError, match="non-empty"):
        await svc.transcribe_bytes(b"")
    with pytest.raises(ValueError, match="non-empty"):
        await svc.synthesize_wav_bytes("   ")

    # 1b. Module without TextToSpeech triggers attribute check
    stt_only_mod = SimpleNamespace(SpeechToText=_FakeSyncStt)
    assert (
        VoiceService(Context(), {"module_loader": lambda: stt_only_mod}).status()[
            "ttsAvailable"
        ]
        is False
    )

    # 2. STT available, weights missing
    missing_weights = tmp_path / "missing.npz"
    partial_mod = SimpleNamespace(
        SpeechToText=_FakeSyncStt,
        TextToSpeech=_FakeSyncTts,
        DEFAULT_WEIGHTS_PATH=str(missing_weights),
    )
    svc_partial = VoiceService(Context(), {"module_loader": lambda: partial_mod})
    st_partial = svc_partial.status()
    assert st_partial["sttAvailable"] is True
    assert st_partial["ttsAvailable"] is False
    assert "weights" in str(st_partial["reason"])
    assert await svc_partial.transcribe_bytes(b"1234") == "sync:4"
    # Second call uses cached STT instance
    assert await svc_partial.transcribe_bytes(b"12") == "sync:2"

    # 3. Weights present + cached per-voice TTS instance + async paths
    weights_file = tmp_path / "woof_int8.npz"
    weights_file.write_bytes(b"npz")
    svc_ready = VoiceService(
        Context(),
        {
            "module_loader": lambda: partial_mod,
            "weights_path": str(weights_file),
            "default_voice": "mira",
        },
    )
    st_ready = svc_ready.status()
    assert st_ready["available"] is True
    assert st_ready["ttsAvailable"] is True
    assert st_ready["weightsPresent"] is True
    assert await svc_ready.synthesize_wav_bytes("hello") == b"WAV:mira:hello"
    # Cached hit and default weights path without weights_path override
    assert (
        await svc_ready.synthesize_wav_bytes("again", voice="mira") == b"WAV:mira:again"
    )
    default_mod = SimpleNamespace(
        SpeechToText=_FakeSyncStt,
        TextToSpeech=_FakeSyncTts,
        DEFAULT_WEIGHTS_PATH=str(weights_file),
    )
    svc_def = VoiceService(Context(), {"module_loader": lambda: default_mod})
    assert await svc_def.synthesize_wav_bytes("default") == b"WAV:juno:default"

    # 4. Injected async STT and TTS overrides
    svc_async = VoiceService(
        Context(),
        {
            "module_loader": lambda: None,
            "stt_instance": _FakeAsyncStt(),
            "tts_instance": _FakeAsyncTts(),
        },
    )
    assert svc_async.status()["ttsAvailable"] is True
    assert await svc_async.transcribe_bytes(b"xyz") == "async:3"
    assert await svc_async.synthesize_wav_bytes("hi") == b"AWAV:hi"
