"""Experimental optional offline voice STT/TTS service (``ctx.voice``)."""

from .component import apply
from .service import VoiceService

__all__ = ["VoiceService", "apply"]
