"""The phone leg: one synthetic caller on one call.

It behaves like a SIP trunk after the codec: a 20 ms frame of 8 kHz audio every 20 ms, speech
or silence, for the whole call. Agent audio comes back on the same socket and is timed on
arrival, so every timing here is what a person on the phone would experience:

- heard latency: caller's last voiced frame -> first voiced frame of the agent's reply
- barge-in: caller starts talking over the agent -> agent audio stops
- talk-over: agent starts talking while the caller is mid-utterance
- early cut: agent starts talking in a pause inside one caller turn
- silence: agent re-prompts (or not) when the caller says nothing
"""
import asyncio
import json
import time
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import websockets

from harness.audio import FRAME, RATE, frame_rms, load_clip
from harness.callers import Caller

SILENCE = b"\x00\x00" * FRAME
VOICED_RMS = 250.0
BOT_TURN_GAP_S = 0.9       # agent quiet this long = its turn is over
THINK_S = 0.45             # caller's gap before answering


@dataclass
class Utterance:
    idx: int
    node: str | None
    text: str
    start: float = 0.0          # first voiced frame sent
    end: float = 0.0            # last voiced frame sent
    parts: list = field(default_factory=list)
    barge_in: bool = False
    reply_start: float | None = None   # first voiced agent frame after `end`
    bot_stop_after_barge: float | None = None


@dataclass
class CallResult:
    caller_id: str
    call_id: str
    account: str
    started_mono: float = 0.0
    duration: float = 0.0
    nodes: list = field(default_factory=list)          # (t, node)
    utterances: list = field(default_factory=list)
    bot_segments: list = field(default_factory=list)   # (start, end) voiced agent audio
    dtmf: list = field(default_factory=list)           # (t, digit)
    silences: list = field(default_factory=list)       # {start, end, reprompt_at}
    transfer: dict | None = None
    hung_up_by: str | None = None
    error: str | None = None

    def to_json(self) -> dict:
        d = asdict(self)
        d["utterances"] = [asdict(u) if not isinstance(u, dict) else u for u in self.utterances]
        return d


class PhoneLeg:
    def __init__(self, caller: Caller, url: str, call_id: str, max_call_s: float = 240,
                 patience_s: float = 20, record: Path | None = None):
        self.c = caller
        self.url = url
        self.call_id = call_id
        self.max_call_s = max_call_s
        self.patience_s = patience_s
        self.record = record
        self.r = CallResult(caller.id, call_id, caller.account)
        self.out = bytearray()            # caller audio waiting to be sent
        self.t0 = 0.0
        self.node: str | None = None
        self.node_seen_at = 0.0
        self.bot_voiced_at = -1.0         # last voiced agent frame
        self.bot_seg_start: float | None = None
        self.done = asyncio.Event()
        self.pending_texts: list[tuple[int, str]] = []   # (byte offset in out, oracle text)
        self._sent_bytes = 0
        self._rec_caller: list[tuple[float, bytes]] = []
        self._rec_bot: list[tuple[float, bytes]] = []
        self.cursor = {k: 0 for k in caller.replies}
        self.barged = False

    def now(self) -> float:
        return time.monotonic() - self.t0

    # ---- agent audio in ------------------------------------------------------------------
    def bot_speaking(self) -> bool:
        return self.bot_voiced_at >= 0 and self.now() - self.bot_voiced_at < 0.3

    def _on_bot_audio(self, pcm: bytes):
        t = self.now()
        if self.record:
            self._rec_bot.append((t, pcm))
        if frame_rms(pcm) > VOICED_RMS:
            if self.bot_seg_start is None or t - self.bot_voiced_at > 0.35:
                if self.bot_seg_start is not None:
                    self.r.bot_segments.append((round(self.bot_seg_start, 3), round(self.bot_voiced_at, 3)))
                self.bot_seg_start = t
                for u in self.r.utterances:
                    if u.end and u.reply_start is None and t >= u.end:
                        u.reply_start = round(t, 3)
            # audio frames arrive in bursts a bit ahead of real time; mark the end of this chunk
            self.bot_voiced_at = t + len(pcm) / 2 / RATE

    async def _receiver(self, ws):
        async for msg in ws:
            if isinstance(msg, bytes):
                self._on_bot_audio(msg)
                continue
            m = json.loads(msg)
            if m.get("type") == "node":
                self.node = m["node"]
                self.node_seen_at = self.now()
                self.r.nodes.append((round(self.now(), 3), self.node))
            elif m.get("type") == "transfer":
                self.r.transfer = {"t": round(self.now(), 3), **m}
            elif m.get("type") == "hangup":
                self.r.hung_up_by = self.r.hung_up_by or "agent"
                break
        self.done.set()

    # ---- caller audio out ----------------------------------------------------------------
    async def _sender(self, ws):
        """One 20 ms frame per tick on a fixed schedule, like RTP."""
        tick = 0
        start = time.monotonic()
        while not self.done.is_set():
            if self.out:
                chunk = bytes(self.out[: FRAME * 2])
                del self.out[: FRAME * 2]
                if len(chunk) < FRAME * 2:
                    chunk += SILENCE[len(chunk):]
            else:
                chunk = SILENCE
            # oracle transcript rides along when its clip starts playing
            while self.pending_texts and self.pending_texts[0][0] <= self._sent_bytes:
                _, text = self.pending_texts.pop(0)
                await ws.send(json.dumps({"type": "stt", "text": text}))
            try:
                await ws.send(chunk)
            except websockets.ConnectionClosed:
                break
            if self.record:
                self._rec_caller.append((self.now(), chunk))
            self._sent_bytes += len(chunk)
            tick += 1
            delay = start + tick * 0.02 - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)

    def _queue_speech(self, parts: list[str], pause_s: float, u: Utterance) -> float:
        """Queue one caller turn; returns when (call time) its last voiced frame will be sent."""
        backlog = len(self.out) / 2 / RATE
        t = self.now() + backlog
        for i, text in enumerate(parts):
            pcm, vs, ve = load_clip(self.c.voice, text)
            # the oracle transcript goes out as the last voiced frame of this part does, the way
            # a streaming STT's final only exists once the words have been said
            self.pending_texts.append((self._sent_bytes + len(self.out) + int(ve * RATE) * 2, text))
            self.out += pcm
            u.parts.append((round(t + vs, 3), round(t + ve, 3)))
            t += len(pcm) / 2 / RATE
            if i < len(parts) - 1 and pause_s:
                self.out += SILENCE * int(pause_s / 0.02)
                t += pause_s
        u.start, u.end = u.parts[0][0], u.parts[-1][1]
        return u.end

    # ---- the script ----------------------------------------------------------------------
    def _next_reply(self, node: str | None):
        if node is None:
            return None
        items = self.c.replies.get(node)
        if not items:
            return None
        i = self.cursor.get(node, 0)
        if i >= len(items):
            return None
        self.cursor[node] = i + 1
        return items[i]

    async def _wait_bot_turn_end(self, timeout: float) -> bool:
        """Wait until the agent has spoken (after the caller's last words) and then gone quiet
        for BOT_TURN_GAP_S."""
        deadline = self.now() + timeout
        last_caller = self.r.utterances[-1].end if self.r.utterances else 0.0
        spoke = False
        while self.now() < deadline and not self.done.is_set():
            lc = self.r.utterances[-1].end if self.r.utterances else 0.0
            if lc != last_caller:          # the caller barged in meanwhile: wait for the answer to that
                last_caller, spoke = lc, False
            if self.bot_speaking() or self.out:
                deadline = self.now() + timeout     # patience counts from the last sound
            if self.bot_speaking() and self.bot_seg_start is not None and self.bot_seg_start > last_caller:
                spoke = True
            elif spoke and self.now() - self.bot_voiced_at >= BOT_TURN_GAP_S and not self.out:
                return True
            await asyncio.sleep(0.02)
        return False

    async def _barge_watch(self):
        b = self.c.barge_in
        while not self.done.is_set() and not self.barged:
            if self.node == b["node"] and self.bot_speaking() and self.bot_seg_start is not None \
                    and self.bot_seg_start >= self.node_seen_at - 0.1 \
                    and self.now() - self.bot_seg_start >= b["after_s"]:
                self.barged = True
                u = Utterance(len(self.r.utterances), self.node, b["say"], barge_in=True)
                self.r.utterances.append(u)
                self._queue_speech([b["say"]], 0, u)
                # time until the agent goes quiet after the caller starts
                while not self.done.is_set() and self.now() < u.start + 6:
                    await asyncio.sleep(0.02)
                    if self.now() > u.start and self.now() - self.bot_voiced_at > 0.1:
                        u.bot_stop_after_barge = round(max(self.bot_voiced_at, u.start) - u.start, 3)
                        break
                return
            await asyncio.sleep(0.02)

    async def _driver(self, ws):
        first = True
        while not self.done.is_set():
            ok = await self._wait_bot_turn_end(self.patience_s if not first else 30)
            first = False
            if self.done.is_set():
                return
            if not ok:
                self.r.hung_up_by = "caller_patience"
                self.done.set()
                return
            item = self._next_reply(self.node)
            if item is None:
                # nothing scripted for this node: stay quiet and let the agent handle it
                silence_start = self.now()
                await self._quiet_until_bot_speaks(silence_start, limit=self.patience_s)
                continue
            await asyncio.sleep(THINK_S)
            if isinstance(item, dict) and "dtmf" in item:
                await asyncio.sleep(0.6)
                self.r.dtmf.append((round(self.now(), 3), item["dtmf"]))
                await ws.send(json.dumps({"type": "dtmf", "digit": str(item["dtmf"])}))
                continue
            if isinstance(item, dict) and "silence_s" in item:
                start = self.now()
                await self._quiet_until(start + item["silence_s"], start)
                item = self._next_reply(self.node)
                if item is None:
                    continue
            parts = item["say"] if isinstance(item, dict) else [item]
            pause = item.get("pause_s", 0) if isinstance(item, dict) else 0
            u = Utterance(len(self.r.utterances), self.node, " ".join(parts))
            self.r.utterances.append(u)
            end = self._queue_speech(parts, pause, u)
            while self.now() < end + 0.05 and not self.done.is_set():
                await asyncio.sleep(0.02)

    async def _quiet_until(self, until: float, start: float):
        """Caller says nothing until `until`; note when (if) the agent re-prompts."""
        rec = {"start": round(start, 3), "end": None, "reprompt_at": None}
        self.r.silences.append(rec)
        while self.now() < until and not self.done.is_set():
            if rec["reprompt_at"] is None and self.bot_speaking() and self.bot_seg_start and self.bot_seg_start > start:
                rec["reprompt_at"] = round(self.bot_seg_start - start, 3)
            await asyncio.sleep(0.02)
        rec["end"] = round(self.now(), 3)

    async def _quiet_until_bot_speaks(self, start: float, limit: float):
        rec = {"start": round(start, 3), "end": None, "reprompt_at": None, "unscripted": True}
        self.r.silences.append(rec)
        while self.now() < start + limit and not self.done.is_set():
            if self.bot_speaking() and self.bot_seg_start and self.bot_seg_start > start:
                rec["reprompt_at"] = round(self.bot_seg_start - start, 3)
                break
            await asyncio.sleep(0.02)
        rec["end"] = round(self.now(), 3)

    async def run(self) -> CallResult:
        url = f"{self.url}?account={self.c.account}&call_id={self.call_id}"
        try:
            async with websockets.connect(url, max_size=None) as ws:
                self.t0 = time.monotonic()
                self.r.started_mono = self.t0
                tasks = [asyncio.create_task(self._receiver(ws)),
                         asyncio.create_task(self._sender(ws)),
                         asyncio.create_task(self._driver(ws))]
                if self.c.barge_in:
                    tasks.append(asyncio.create_task(self._barge_watch()))
                try:
                    await asyncio.wait_for(self.done.wait(), timeout=self.max_call_s)
                except asyncio.TimeoutError:
                    self.r.hung_up_by = "max_duration"
                    self.done.set()
                await asyncio.sleep(0.3)
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if self.r.hung_up_by != "agent":
                    await ws.close()
        except Exception as e:
            self.r.error = f"{type(e).__name__}: {e}"[:300]
        if self.bot_seg_start is not None:
            self.r.bot_segments.append((round(self.bot_seg_start, 3), round(self.bot_voiced_at, 3)))
        self.r.duration = round(self.now(), 3)
        if self.record:
            self._write_recording()
        return self.r

    def _write_recording(self):
        """Stereo WAV: caller left, agent right, laid out on the call's timeline."""
        n = int((self.now() + 1) * RATE)
        st = np.zeros((n, 2), dtype=np.int16)
        for ch, chunks in ((0, self._rec_caller), (1, self._rec_bot)):
            for t, pcm in chunks:
                a = np.frombuffer(pcm, dtype=np.int16)
                i = int(t * RATE)
                st[i:i + len(a), ch] = a[: max(0, n - i)]
        self.record.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(self.record), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(st.tobytes())
