"""Speech services that run with no keys.

OracleSTTService: the harness knows what each synthetic caller said, so it sends the words
as a side-channel message while it streams the audio. This service holds them and releases a
final transcript a fixed delay after VAD says the caller stopped, which is how a streaming STT
behaves from the pipeline's point of view. The audio itself still goes through Silero VAD and
the Smart Turn model, so turn-taking is real. The STT delay is simulated, and the README says so.

SayTTSService: macOS `say`, rendered at 8 kHz. Real audio, real time to first byte, no key.
SyntheticTTSService: for Linux CI. Speech-shaped noise as long as the words would take to say,
after a fixed delay. Its time to first byte is simulated.
"""
import asyncio
import os
import shutil
import tempfile
import wave
from collections.abc import AsyncGenerator

import numpy as np
from loguru import logger

from pipecat.frames.frames import (
    ErrorFrame,
    Frame,
    InputTransportMessageFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.utils.time import time_now_iso8601

SAMPLE_RATE = 8000


class OracleSTTService(STTService):
    def __init__(self, *, delay_ms: int = 220, **kwargs):
        super().__init__(ttfs_p99_latency=delay_ms / 1000 + 0.05, **kwargs)
        self._delay = delay_ms / 1000
        self._pending: list[str] = []
        self._task: asyncio.Task | None = None
        self._speaking = False

    def can_generate_metrics(self) -> bool:
        return False

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        yield None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputTransportMessageFrame):
            msg = frame.message if isinstance(frame.message, dict) else {}
            if msg.get("type") == "stt" and msg.get("text"):
                self._pending.append(msg["text"])
                # the VAD can call the end of speech before the words are in (a mid-sentence
                # pause, or a quiet tail): then release as if the stop came now
                if not self._speaking and not self._task:
                    self._task = self.create_task(self._release())
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._speaking = False
            if self._pending and not self._task:
                self._task = self.create_task(self._release())
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            self._speaking = True

    async def _release(self):
        try:
            await asyncio.sleep(self._delay)
            text = " ".join(self._pending).strip()
            self._pending.clear()
            if text:
                await self.push_frame(TranscriptionFrame(text, "caller", time_now_iso8601(),
                                                         finalized=True))
        finally:
            self._task = None


def _speech_like(seconds: float, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Noise shaped into ~4 syllables a second, loud enough for a VAD and an energy meter."""
    n = int(seconds * sample_rate)
    rng = np.random.default_rng(n)
    t = np.arange(n) / sample_rate
    env = np.clip(np.sin(2 * np.pi * 2.0 * t) ** 2 * 1.4, 0, 1)
    sig = rng.normal(0, 1, n) * env * 2600 + np.sin(2 * np.pi * 180 * t) * env * 1800
    return np.clip(sig, -32000, 32000).astype(np.int16).tobytes()


class SyntheticTTSService(TTSService):
    def __init__(self, *, ttfb_ms: int = 180, words_per_sec: float = 2.8, **kwargs):
        super().__init__(push_start_frame=True, push_stop_frames=True, sample_rate=SAMPLE_RATE,
                         **kwargs)
        self._ttfb = ttfb_ms / 1000
        self._wps = words_per_sec

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        await asyncio.sleep(self._ttfb)
        await self.stop_ttfb_metrics()
        secs = max(0.4, len(text.split()) / self._wps)
        audio = _speech_like(secs)
        step = SAMPLE_RATE * 2 // 5  # 200 ms per frame
        for i in range(0, len(audio), step):
            yield TTSAudioRawFrame(audio=audio[i:i + step], sample_rate=SAMPLE_RATE,
                                   num_channels=1, context_id=context_id)


class SayTTSService(TTSService):
    def __init__(self, *, voice: str = "Karen", **kwargs):
        # Karen is the en_AU voice that ships with macOS.
        super().__init__(push_start_frame=True, push_stop_frames=True, sample_rate=SAMPLE_RATE,
                         **kwargs)
        self._voice = voice

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            proc = await asyncio.create_subprocess_exec(
                "say", "-v", self._voice, "-r", "190", "-o", path, "--file-format=WAVE",
                f"--data-format=LEI16@{SAMPLE_RATE}", text,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await proc.communicate()
            if proc.returncode != 0:
                yield ErrorFrame(error=f"say failed: {err.decode()[:200]}")
                return
            await self.stop_ttfb_metrics()
            with wave.open(path, "rb") as w:
                audio = w.readframes(w.getnframes())
            step = SAMPLE_RATE * 2 // 5
            for i in range(0, len(audio), step):
                yield TTSAudioRawFrame(audio=audio[i:i + step], sample_rate=SAMPLE_RATE,
                                       num_channels=1, context_id=context_id)
        finally:
            os.unlink(path)


def make_tts(kind: str, synthetic_ttfb_ms: int, **kwargs) -> TTSService:
    if kind == "auto":
        kind = "say" if shutil.which("say") else "synthetic"
    logger.info(f"TTS: {kind}")
    if kind == "say":
        return SayTTSService(**kwargs)
    return SyntheticTTSService(ttfb_ms=synthetic_ttfb_ms, **kwargs)
