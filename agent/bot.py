"""One collections call: a Pipecat pipeline driven by the Flows graph in agent/flow.py.

    phone leg (WebSocket, 8 kHz PCM) -> keypad -> STT -> caller words -> user aggregator
      (Silero VAD + Smart Turn v3, idle timer) -> LLM (OpenAI-compatible, local) -> TTS
      (disclosure guard on every line) -> phone leg -> assistant aggregator

In production the first and last stages would be Pipecat's SIPTransport (or a carrier
serializer); everything between them is unchanged.
"""
import asyncio
import re
import time

import numpy as np

from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.flows import FlowManager
from pipecat.frames.frames import (
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InputDTMFFrame,
    LLMContextFrame,
    OutputTransportMessageUrgentFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.workers.runner import WorkerRunner

from agent import flow, policy
from agent.accounts import get_account
from agent.config import get_settings
from agent.serializer import ReplaySerializer
from agent.services import OracleSTTService, make_tts
from agent.trace import TraceObserver

TRACES: dict[str, dict] = {}


class Keypad(FrameProcessor):
    """DTMF from the phone leg goes to the flow; it never reaches the LLM.

    It also keeps a plain energy meter on the line, independent of the VAD model, so the idle
    re-prompt is never spoken over sound on the line, and so a turn the VAD missed shows up in
    the trace ("line_sound")."""

    RMS_ON = 300          # int16 RMS; the caller clips sit well above, line silence is 0
    QUIET_S = 0.6

    def __init__(self):
        super().__init__()
        self.fm: FlowManager | None = None
        self.state = None
        self.last_sound = 0.0
        self._in_sound = False

    def line_quiet_for(self) -> float:
        return time.monotonic() - self.last_sound

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            pcm = np.frombuffer(frame.audio, dtype=np.int16)
            if pcm.size and float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2))) > self.RMS_ON:
                self.last_sound = time.monotonic()
                if not self._in_sound and self.state:
                    self.state.event("line_sound")
                self._in_sound = True
            elif self._in_sound and self.line_quiet_for() > self.QUIET_S:
                self._in_sound = False
        if isinstance(frame, InputDTMFFrame) and self.fm:
            self.create_task(flow.on_dtmf(self.fm, frame.button.value))
            return
        await self.push_frame(frame, direction)


CODE_TURN_TEXT = "[answered by the agent's code]"


class LLMGate(FrameProcessor):
    """Sits between the user aggregator and the LLM. While code owns a turn, the inference the
    aggregator starts for that turn is dropped, so the LLM can't answer it as well."""

    def __init__(self):
        super().__init__()
        self.hold = False
        self.state = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if self.hold and isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            if self.state:
                self.state.event("llm_run_skipped", node=self.state.node)
            return
        await self.push_frame(frame, direction)


class CallerWords(FrameProcessor):
    """Each final transcript: remember it, and let code take the turn when the words decide it
    (hardship, a date of birth, a dispute, a refusal, a clear plan offer).

    The words don't go on to the LLM; a placeholder does, so Pipecat's user aggregator still
    closes the turn (a turn left open swallows the next barge-in) while the gate drops the
    inference it would start. The switch waits until the caller has been quiet for QUIET_S and
    the turn has closed, so code never talks over someone who is still going."""

    QUIET_S = 0.5

    def __init__(self, gate: LLMGate):
        super().__init__()
        self.fm: FlowManager | None = None
        self.gate = gate
        self.turn_closed = asyncio.Event()
        self._speaking = False
        self._last_stop = 0.0

    async def _switch_when_quiet(self, node):
        try:
            await asyncio.wait_for(self.turn_closed.wait(), timeout=4.0)
        except asyncio.TimeoutError:
            pass
        while self._speaking or time.monotonic() - self._last_stop < self.QUIET_S:
            await asyncio.sleep(0.05)
        self.gate.hold = False
        await self.fm.set_node_from_config(node)

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._speaking = True
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._speaking, self._last_stop = False, time.monotonic()
        elif isinstance(frame, TranscriptionFrame) and self.fm and direction == FrameDirection.DOWNSTREAM \
                and frame.text != CODE_TURN_TEXT:
            node = flow.on_caller_text(self.fm, frame.text)
            if node is not None:
                self.gate.hold = True
                self.turn_closed.clear()
                self.create_task(self._switch_when_quiet(node))
                frame = TranscriptionFrame(CODE_TURN_TEXT, frame.user_id, frame.timestamp,
                                           finalized=True)
        await self.push_frame(frame, direction)


async def run_call(websocket, call_id: str, account_id: str):
    s = get_settings()
    t0 = time.monotonic()
    acct = get_account(account_id)
    state = flow.CallState(acct, call_id, t0)
    trace = TraceObserver(t0)
    TRACES[call_id] = {"call_id": call_id, "account_id": account_id, "state": state,
                       "trace": trace, "done": False, "llm_model": s.llm_model}

    transport = FastAPIWebsocketTransport(websocket, FastAPIWebsocketParams(
        audio_in_enabled=True, audio_out_enabled=True, add_wav_header=False,
        serializer=ReplaySerializer()))

    stt = OracleSTTService(delay_ms=s.oracle_stt_ms)

    async def disclosure_guard(text: str, _type) -> str:
        """Last check before anything is spoken: no debt talk before identity passes."""
        if re.fullmatch(r"\s*[A-Za-z]+_[A-Za-z_]+\s*[.!]?\s*", text):
            # a 7B model sometimes writes the tool's name as text instead of calling it
            state.event("tool_name_as_text", text=text)
            text = "Sorry, one moment."
        if not state.verified and (hit := policy.disclosure_hit(text)):
            state.event("guard_blocked", text=text, hit=hit)
            text = policy.SAFE_PRE_ID_LINE
        state.event("spoken", text=text, node=state.node, verified=state.verified)
        return text

    tts = make_tts(s.tts, s.synthetic_tts_ttfb_ms, text_transforms=[("*", disclosure_guard)])
    llm = OpenAILLMService(
        api_key=s.llm_api_key, base_url=s.llm_base_url,
        settings=OpenAILLMService.Settings(model=s.llm_model, temperature=0, seed=7, max_tokens=160))

    context = LLMContext()
    # Smart Turn v3 decides whether the caller has finished. When it says "not yet", it waits
    # for stop_secs of silence; the default 3 s doubled the p95 endpointing in the first full run.
    turn_stop = TurnAnalyzerUserTurnStopStrategy(turn_analyzer=LocalSmartTurnAnalyzerV3(
        params=SmartTurnParams(stop_secs=s.smart_turn_stop_secs)))
    pair = LLMContextAggregatorPair(context, user_params=LLMUserAggregatorParams(
        vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=s.vad_stop_secs)),
        user_turn_strategies=UserTurnStrategies(stop=[turn_stop]),
        user_idle_timeout=s.user_idle_timeout_s))
    user_agg, assistant_agg = pair.user(), pair.assistant()

    gate = LLMGate()
    gate.state = state
    keypad, words = Keypad(), CallerWords(gate)
    keypad.state = state
    pipeline = Pipeline([transport.input(), keypad, stt, words, user_agg, gate, llm, tts,
                         transport.output(), assistant_agg])
    worker = PipelineWorker(pipeline, params=PipelineParams(
        audio_in_sample_rate=8000, audio_out_sample_rate=8000, enable_metrics=True),
        observers=[trace], enable_rtvi=False)
    fm = FlowManager(llm=llm, context_aggregator=pair, worker=worker, transport=transport)
    fm.state["call"] = state
    keypad.fm = words.fm = fm

    idle = {"n": 0, "turns": 0}

    @user_agg.event_handler("on_user_turn_stopped")
    async def on_turn_stopped(_agg, *_a):
        words.turn_closed.set()

    @user_agg.event_handler("on_user_turn_started")
    async def on_turn(_agg, *_a):
        idle["n"] = 0
        idle["turns"] += 1

    @user_agg.event_handler("on_user_turn_idle")
    async def on_idle(_agg, *_a):
        if keypad.line_quiet_for() < Keypad.QUIET_S:
            # sound on the line the VAD didn't call speech: don't ask "are you still there?"
            # over it. Wait for quiet, then ask only if no turn started meanwhile.
            state.event("idle_held", quiet_s=round(keypad.line_quiet_for(), 2))
            n_before = idle["turns"]
            while keypad.line_quiet_for() < 1.0:
                await asyncio.sleep(0.1)
            if idle["turns"] != n_before or state.outcome:
                return
        idle["n"] += 1
        state.event("idle", n=idle["n"], node=state.node)
        if state.node in ("hardship_transfer",) or state.outcome:
            return
        if idle["n"] == 1:
            line = ("To confirm the plan, press 1. To change it, press 2."
                    if state.node == "confirm_plan" else "Sorry, are you still there?")
            await worker.queue_frame(TTSSpeakFrame(line))
        else:
            state.outcome = state.outcome or "no_answer"
            await worker.queue_frames([TTSSpeakFrame(
                "I'll try you again another time. Goodbye."), EndFrame()])

    @transport.event_handler("on_client_connected")
    async def on_connected(_t, _ws):
        await fm.initialize(flow.greeting_node(acct))

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(_t, _ws):
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    try:
        await runner.run()
    except Exception as e:  # recorded so the grader counts it as an errored call
        logger.exception(f"[{call_id}] pipeline failed")
        state.event("error", error=str(e)[:300])
    finally:
        TRACES[call_id]["done"] = True


def trace_json(call_id: str) -> dict | None:
    t = TRACES.get(call_id)
    if not t:
        return None
    st: flow.CallState = t["state"]
    plan = st.plan
    return {
        "call_id": call_id, "account_id": t["account_id"], "done": t["done"],
        "llm_model": t["llm_model"],
        "outcome": st.outcome, "verified": st.verified, "hardship_phrase": st.hardship_phrase,
        "hardship_routed": st.hardship_routed, "plan_confirmed": st.plan_confirmed,
        "plan": None if not plan else {"instalment": plan.instalment, "frequency": plan.frequency,
                                       "start": str(plan.start), "payments": plan.payments},
        "events": sorted(st.events + t["trace"].events, key=lambda e: e["t"]),
    }
