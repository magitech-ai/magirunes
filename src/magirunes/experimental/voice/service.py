"""Optional ``voice_io`` bridge for offline STT transcription and TTS synthesis."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from animas import Context, Service


def _load_voice_io_module() -> Any | None:
    """Dynamically import ``voice_io`` when installed; return ``None`` otherwise."""
    if importlib.util.find_spec("voice_io") is None:
        return None
    return importlib.import_module("voice_io")


def _default_stt_available(module: Any) -> bool:
    return hasattr(module, "SpeechToText")


def _default_tts_available(module: Any, weights_path: str | None) -> bool:
    if not hasattr(module, "TextToSpeech"):
        return False
    candidate = weights_path or getattr(module, "DEFAULT_WEIGHTS_PATH", None)
    return isinstance(candidate, str) and bool(candidate) and Path(candidate).is_file()


class VoiceService(Service):
    """Offline voice capabilities (STT transcription + weight-gated TTS synthesis)."""

    provide = "voice"

    def __init__(self, ctx: Context, config: Mapping[str, Any] | None = None) -> None:
        super().__init__(ctx, "voice")
        cfg = dict(config or {})
        weights = cfg.get("weights_path")
        self._weights_path: str | None = (
            str(weights).strip()
            if isinstance(weights, str) and weights.strip()
            else None
        )
        default_voice = cfg.get("default_voice", "juno")
        self._default_voice: str = (
            str(default_voice).strip()
            if isinstance(default_voice, str) and default_voice.strip()
            else "juno"
        )
        loader = cfg.get("module_loader")
        self._load_module: Callable[[], Any | None] = (
            loader if callable(loader) else _load_voice_io_module
        )
        self._stt_instance: Any | None = cfg.get("stt_instance")
        self._tts_instances: dict[str, Any] = {}
        tts_override = cfg.get("tts_instance")
        if tts_override is not None:
            self._tts_instances["__override__"] = tts_override

    def status(self) -> dict[str, Any]:
        """Report whether STT and TTS are ready on the local machine."""
        has_injected_stt = self._stt_instance is not None
        has_injected_tts = "__override__" in self._tts_instances
        mod = self._load_module()
        if mod is None and not has_injected_stt and not has_injected_tts:
            return {
                "available": False,
                "sttAvailable": False,
                "ttsAvailable": False,
                "weightsPresent": False,
                "reason": "voice_io package is not installed",
            }
        stt_ok = has_injected_stt or (mod is not None and _default_stt_available(mod))
        weights_ok = has_injected_tts or (
            mod is not None and _default_tts_available(mod, self._weights_path)
        )
        tts_ok = weights_ok
        reason = None
        if not tts_ok and mod is not None:
            reason = "voice_io TTS weights file was not found"
        return {
            "available": bool(stt_ok or tts_ok),
            "sttAvailable": bool(stt_ok),
            "ttsAvailable": bool(tts_ok),
            "weightsPresent": bool(weights_ok),
            "reason": reason,
        }

    def _get_stt(self) -> Any:
        if self._stt_instance is not None:
            return self._stt_instance
        mod = self._load_module()
        if mod is None or not _default_stt_available(mod):
            raise RuntimeError("voice_io SpeechToText is unavailable")
        self._stt_instance = mod.SpeechToText()
        return self._stt_instance

    def _get_tts(self, voice: str | None) -> Any:
        if "__override__" in self._tts_instances:
            return self._tts_instances["__override__"]
        mod = self._load_module()
        if mod is None or not _default_tts_available(mod, self._weights_path):
            raise RuntimeError("voice_io TextToSpeech weights are unavailable")
        chosen_voice = (
            voice.strip()
            if isinstance(voice, str) and voice.strip()
            else self._default_voice
        )
        cached = self._tts_instances.get(chosen_voice)
        if cached is not None:
            return cached
        kwargs: dict[str, Any] = {"voice": chosen_voice}
        if self._weights_path is not None:
            kwargs["weights"] = self._weights_path
        instance = mod.TextToSpeech(**kwargs)
        self._tts_instances[chosen_voice] = instance
        return instance

    async def transcribe_bytes(self, audio_bytes: bytes) -> str:
        """Decode *audio_bytes* via ``voice_io`` STT and return transcribed text."""
        if not audio_bytes:
            raise ValueError("audio payload must be non-empty")
        stt = self._get_stt()
        if hasattr(stt, "atranscribe_bytes"):
            res = await stt.atranscribe_bytes(audio_bytes)
        else:
            res = await asyncio.to_thread(stt.transcribe_bytes, audio_bytes)
        return str(getattr(res, "text", res))

    async def synthesize_wav_bytes(
        self,
        text: str,
        *,
        voice: str | None = None,
    ) -> bytes:
        """Synthesize *text* via ``voice_io`` TTS and return PCM WAV bytes."""
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("text must be non-empty")
        tts = self._get_tts(voice)
        if hasattr(tts, "asynthesize_wav_bytes"):
            return bytes(await tts.asynthesize_wav_bytes(cleaned))
        return bytes(await asyncio.to_thread(tts.synthesize_wav_bytes, cleaned))


__all__ = ["VoiceService"]
