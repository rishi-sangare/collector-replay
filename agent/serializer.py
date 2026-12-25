"""Wire format between the agent and the harness's phone leg.

Binary messages are 16-bit PCM at 8 kHz, mono, both ways: the same audio a SIP trunk carries
after G.711 decoding. Text messages are JSON events:

  caller -> agent   {"type": "stt", "text": ...}        oracle transcript (see services.py)
                    {"type": "dtmf", "digit": "1"}      a keypad press
  agent -> caller   {"type": "node", "node": ...}       the flow entered a node
                    {"type": "clear"}                   barge-in: drop queued agent audio
                    {"type": "transfer", ...}           warm transfer requested
                    {"type": "hangup"}                  the agent ended the call
"""
import json

from loguru import logger

from pipecat.audio.dtmf.types import KeypadEntry
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InputDTMFFrame,
    InputTransportMessageFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
    OutputTransportMessageUrgentFrame,
)
from pipecat.serializers.base_serializer import FrameSerializer

WIRE_RATE = 8000


class ReplaySerializer(FrameSerializer):
    def __init__(self):
        super().__init__(FrameSerializer.InputParams(audio_in_sample_rate=WIRE_RATE,
                                                     audio_out_sample_rate=WIRE_RATE))
        self._ended = False

    async def serialize(self, frame: Frame) -> list[str | bytes]:
        if isinstance(frame, (EndFrame, CancelFrame)):
            if self._ended:
                return []
            self._ended = True
            return [json.dumps({"type": "hangup"})]
        if isinstance(frame, InterruptionFrame):
            await self._reset_audio_out()
            return [json.dumps({"type": "clear"})]
        if isinstance(frame, OutputAudioRawFrame):
            data = await self._resample_audio_out(frame)
            return [data] if data else []
        if isinstance(frame, (OutputTransportMessageFrame, OutputTransportMessageUrgentFrame)):
            if self.should_ignore_frame(frame):
                return []
            return [json.dumps(frame.message)]
        return []

    async def deserialize(self, data: str | bytes) -> list[Frame]:
        if isinstance(data, bytes):
            audio = await self._resample_audio_in(data)
            if not audio:
                return []
            return [InputAudioRawFrame(audio=audio, num_channels=1, sample_rate=self._sample_rate)]
        try:
            msg = json.loads(data)
        except json.JSONDecodeError:
            logger.warning(f"bad message from caller: {data[:120]!r}")
            return []
        if msg.get("type") == "dtmf":
            try:
                return [InputDTMFFrame(KeypadEntry(str(msg.get("digit"))))]
            except ValueError:
                return []
        return [InputTransportMessageFrame(message=msg)]
