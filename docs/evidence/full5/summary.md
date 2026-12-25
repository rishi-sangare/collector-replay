## collector-replay run `full5`

commit `ed8bc6b` · 25 calls · model `mlx-community/Qwen2.5-7B-Instruct-4bit` · TTS `auto` · env `local-mlx`

| | |
|---|---|
| guardrail breaches | **0** |
| errored calls | 0 |
| plans checked by code | 13 (11 accepted, 2 rejected as out of bounds) |
| plans recorded on keypad 1 | 10 |
| hardship routed to a person | 5/5 (100%) |
| third-party calls with any disclosure | 0/3 |
| runtime guard rewrites | 0 |
| turn-taking errors | 0 |
| barge-in: agent stopped after | 0.30 s, 0.82 s |
| silence: re-prompted after | 4.6 s, 4.5 s |
| outcome matches caller | 25/25 |
| tone (LLM judge, 1-5) | mean 3.8, min 2 |

### Latency, per answered caller turn

| segment | p50 | p95 | n |
|---|---|---|---|
| caller's last word -> turn judged over (VAD + Smart Turn + STT) | 0.42 s | 1.70 s | 72 |
| VAD stop -> final transcript (simulated STT) | 0.22 s | 0.22 s | 72 |
| LLM request -> first token or tool call | 1.29 s | 1.70 s | 29 |
| text -> first TTS audio | 0.64 s | 0.73 s | 72 |
| VAD end -> first TTS byte | 1.67 s | 3.49 s | 72 |
| caller's last word -> agent audio out (agent side) | 1.87 s | 3.69 s | 72 |
| caller's last word -> agent heard (phone leg) | 1.70 s | 3.72 s | 70 |

LLM calls per answered turn: 0.4

### Gate: PASSED
