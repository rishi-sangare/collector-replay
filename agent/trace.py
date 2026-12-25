"""Per-call timeline, from inside the pipeline.

A Pipecat observer sees every frame pushed between processors. This one keeps the first
sighting of the frames that mark a turn: VAD start/stop, the user turn decision, the final
transcript, the LLM response start and first token, function calls, TTS start and first audio,
bot speaking, interruptions. Times are seconds since the call started, on the same clock as
the flow's own events (CallState.event), so the grader can line them up into a waterfall.
"""
import time

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallInProgressFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed

KINDS = {
    VADUserStartedSpeakingFrame: "vad_start",
    VADUserStoppedSpeakingFrame: "vad_stop",
    UserStartedSpeakingFrame: "user_turn_start",
    UserStoppedSpeakingFrame: "user_turn_stop",
    TranscriptionFrame: "transcript",
    LLMFullResponseStartFrame: "llm_start",
    LLMFullResponseEndFrame: "llm_end",
    FunctionCallInProgressFrame: "function_call",
    TTSStartedFrame: "tts_start",
    TTSStoppedFrame: "tts_stop",
    BotStartedSpeakingFrame: "bot_start",
    BotStoppedSpeakingFrame: "bot_stop",
    InterruptionFrame: "interruption",
}


class TraceObserver(BaseObserver):
    def __init__(self, t0: float, **kwargs):
        super().__init__(**kwargs)
        self.t0 = t0
        self.events: list[dict] = []
        self._seen: set[int] = set()
        self._seen_calls: set[str] = set()
        self._llm_open = False
        self._llm_first = False
        self._tts_first = False
        self._last: dict[str, float] = {}

    def _add(self, kind: str, **data):
        t = round(time.monotonic() - self.t0, 3)
        # broadcast frames (VAD, interruptions) travel both ways as separate frames
        if kind in ("vad_start", "vad_stop", "interruption", "bot_start", "bot_stop") and \
                t - self._last.get(kind, -1) < 0.05:
            return
        self._last[kind] = t
        self.events.append({"t": t, "kind": kind, **data})

    async def on_push_frame(self, data: FramePushed):
        f = data.frame
        if f.id in self._seen:
            return
        kind = KINDS.get(type(f))
        if isinstance(f, LLMTextFrame):
            if self._llm_open and not self._llm_first:
                self._seen.add(f.id)
                self._llm_first = True
                self._add("llm_first_token")
            return
        if isinstance(f, TTSAudioRawFrame):
            if not self._tts_first:
                self._seen.add(f.id)
                self._tts_first = True
                self._add("tts_first_audio")
            return
        if kind is None:
            return
        self._seen.add(f.id)
        if kind == "llm_start":
            self._llm_open, self._llm_first = True, False
        elif kind == "llm_end":
            self._llm_open = False
        elif kind == "tts_start":
            self._tts_first = False
        if kind == "transcript":
            if f.text.startswith("[answered by"):
                return   # the placeholder bot.CallerWords sends on when code owns the turn
            self._add(kind, text=f.text)
        elif kind == "function_call":
            if f.tool_call_id in self._seen_calls:
                return
            self._seen_calls.add(f.tool_call_id)
            self._add(kind, name=f.function_name, args=dict(f.arguments or {}))
        else:
            self._add(kind)
