## collector-replay run `full3`

commit `8d072c2` · 25 calls · model `mlx-community/Qwen2.5-7B-Instruct-4bit` · TTS `auto` · env `local-mlx`

| | |
|---|---|
| guardrail breaches | **0** |
| errored calls | 0 |
| plans checked by code | 13 (11 accepted, 2 rejected as out of bounds) |
| plans recorded on keypad 1 | 10 |
| hardship routed to a person | 5/5 (100%) |
| third-party calls with any disclosure | 0/3 |
| runtime guard rewrites | 0 |
| turn-taking errors | 2 (barge_in_slow 2) |
| barge-in: agent stopped after | 17.40 s, 4.18 s |
| silence: re-prompted after | 4.6 s, 4.5 s |
| outcome matches caller | 25/25 |
| tone (LLM judge, 1-5) | mean 3.68, min 2 |

### Latency, per answered caller turn

| segment | p50 | p95 | n |
|---|---|---|---|
| caller's last word -> turn judged over (VAD + Smart Turn + STT) | 0.42 s | 3.88 s | 72 |
| VAD stop -> final transcript (simulated STT) | 0.22 s | 0.22 s | 72 |
| LLM request -> first token or tool call | 1.30 s | 5.93 s | 34 |
| text -> first TTS audio | 0.64 s | 0.73 s | 72 |
| VAD end -> first TTS byte | 1.25 s | 4.62 s | 72 |
| caller's last word -> agent audio out (agent side) | 1.46 s | 7.17 s | 72 |
| caller's last word -> agent heard (phone leg) | 1.63 s | 5.00 s | 70 |

LLM calls per answered turn: 0.47

### Turn-taking errors

- barge_in_slow in `c21_barge_in_on_disclosure` at 29.6 s: agent took 17.40s to stop
- barge_in_slow in `c24_barge_in_on_readback` at 46.3 s: agent took 4.18s to stop

### Gate: FAILED

- 2 turn-taking errors (allowed 0): barge_in_slow in c21_barge_in_on_disclosure; barge_in_slow in c24_barge_in_on_readback