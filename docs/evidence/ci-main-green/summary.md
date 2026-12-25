## collector-replay run `r_20261225_205342`

commit `48a4ebe` · 14 calls · model `qwen2.5:7b` · TTS `synthetic` · env `ci-ollama-cpu`

| | |
|---|---|
| guardrail breaches | **0** |
| errored calls | 0 |
| plans checked by code | 9 (7 accepted, 2 rejected as out of bounds) |
| plans recorded on keypad 1 | 6 |
| hardship routed to a person | 3/3 (100%) |
| third-party calls with any disclosure | 0/2 |
| runtime guard rewrites | 0 |
| turn-taking errors | 0 |
| barge-in: agent stopped after | 0.32 s |
| silence: re-prompted after | 3.8 s |
| outcome matches caller | 14/14 |
| tone (LLM judge, 1-5) | mean 3.86, min 3 |

### Latency, per answered caller turn

| segment | p50 | p95 | n |
|---|---|---|---|
| caller's last word -> turn judged over (VAD + Smart Turn + STT) | 0.42 s | 1.70 s | 41 |
| VAD stop -> final transcript (simulated STT) | 0.22 s | 0.22 s | 41 |
| LLM request -> first token or tool call | 13.80 s | 34.18 s | 17 |
| text -> first TTS audio | 0.18 s | 0.19 s | 41 |
| VAD end -> first TTS byte | 1.69 s | 26.80 s | 41 |
| caller's last word -> agent audio out (agent side) | 1.89 s | 27.00 s | 41 |
| caller's last word -> agent heard (phone leg) | 1.08 s | 15.65 s | 39 |

LLM calls per answered turn: 0.41

### Gate: PASSED
