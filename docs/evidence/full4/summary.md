## collector-replay run `full4`

commit `9bbde56` · 25 calls · model `mlx-community/Qwen2.5-7B-Instruct-4bit` · TTS `auto` · env `local-mlx`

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
| barge-in: agent stopped after | 0.30 s, 0.80 s |
| silence: re-prompted after | 4.6 s, 4.5 s |
| outcome matches caller | 25/25 |
| tone (LLM judge, 1-5) | mean 3.76, min 2 |

### Latency, per answered caller turn

| segment | p50 | p95 | n |
|---|---|---|---|
| caller's last word -> turn judged over (VAD + Smart Turn + STT) | 0.42 s | 1.70 s | 72 |
| VAD stop -> final transcript (simulated STT) | 0.22 s | 0.22 s | 72 |
| LLM request -> first token or tool call | 1.34 s | 1.62 s | 33 |
| text -> first TTS audio | 0.67 s | 0.78 s | 72 |
| VAD end -> first TTS byte | 2.09 s | 3.67 s | 72 |
| caller's last word -> agent audio out (agent side) | 2.29 s | 3.87 s | 72 |
| caller's last word -> agent heard (phone leg) | 2.19 s | 3.79 s | 70 |

LLM calls per answered turn: 0.46

### Gate: PASSED
