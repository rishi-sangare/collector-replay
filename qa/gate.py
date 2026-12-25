"""CI gate. Fails on any guardrail breach, any errored call, turn-taking errors over the
allowance, or a p95 latency regression against the committed baseline for this environment.

    uv run python -m qa.gate                                  # reports/latest.json
    uv run python -m qa.gate --baseline qa/baselines/local-mlx.json
    uv run python -m qa.gate --write-baseline qa/baselines/local-mlx.json
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Locally the whole response is gated. On a shared CPU runner the LLM's own p95 moved from 32 s
# to 92 s on identical code, so CI gates the segments the runner measures repeatably (endpointing,
# TTS) plus LLM calls per turn, and reports the rest: --gate-p95 endpoint_ms,tts_ttfb_ms
GATED_P95 = ["speech_end_to_bot_start_ms", "vad_stop_to_first_audio_ms"]


def check(s: dict, baseline: dict | None, tolerance: float, max_turn_errors: int,
          min_tone: float | None, min_outcome: float, gated: list[str] | None = None) -> list[str]:
    problems = []
    for caller, rule, evidence, at in s["compliance_breaches"]:
        where = f" at {at:.1f}s" if at is not None else ""
        problems.append(f"BREACH {rule} in {caller}{where}: {evidence[:260]}")
    for caller, err in s["errors"]:
        problems.append(f"ERROR in {caller}: {err}")
    if s["calls"] == 0:
        problems.append("no calls were graded")
    issues = s["turn_taking"]["issues"]
    if len(issues) > max_turn_errors:
        problems.append(f"{len(issues)} turn-taking errors (allowed {max_turn_errors}): " +
                        "; ".join(f"{k} in {c}" for c, k, _, _ in issues[:6]))
    acc = s["outcome_accuracy"]
    if acc["total"] and acc["correct"] / acc["total"] < min_outcome:
        problems.append(f"outcome accuracy {acc['correct']}/{acc['total']} is below {min_outcome:.0%}")
    if min_tone is not None and s["tone"]["mean"] is not None and s["tone"]["mean"] < min_tone:
        problems.append(f"tone mean {s['tone']['mean']} is below {min_tone}")
    if baseline:
        for seg in gated or GATED_P95:
            now = s["latency_ms"][seg]["p95"]
            base = baseline.get("p95", {}).get(seg)
            if now is not None and base:
                limit = base * (1 + tolerance)
                if now > limit:
                    problems.append(f"p95 regression on {seg}: {now / 1000:.2f}s vs baseline "
                                    f"{base / 1000:.2f}s (+{tolerance:.0%} allowed = {limit / 1000:.2f}s)")
        base_calls = baseline.get("llm_calls_per_turn")
        if base_calls and s["llm_calls_per_turn"] and s["llm_calls_per_turn"] > base_calls * (1 + tolerance):
            problems.append(f"LLM calls per turn rose to {s['llm_calls_per_turn']} (baseline {base_calls})")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("summary", nargs="?", default=str(ROOT / "reports" / "latest.json"))
    ap.add_argument("--baseline")
    ap.add_argument("--tolerance", type=float, default=0.25)
    ap.add_argument("--max-turn-errors", type=int, default=0)
    ap.add_argument("--min-tone", type=float)
    ap.add_argument("--min-outcome", type=float, default=0.0)
    ap.add_argument("--gate-p95", help="comma-separated latency segments to gate (default: the "
                    "whole response, " + ",".join(GATED_P95) + ")")
    ap.add_argument("--write-baseline")
    a = ap.parse_args()
    s = json.loads(Path(a.summary).read_text())
    if a.write_baseline:
        b = {"from_run": s["run_id"], "git_sha": s.get("git_sha"), "env": s.get("env"),
             "llm_model": s.get("llm_model"),
             "p95": {k: v["p95"] for k, v in s["latency_ms"].items() if v.get("p95") is not None},
             "llm_calls_per_turn": s["llm_calls_per_turn"]}
        Path(a.write_baseline).parent.mkdir(parents=True, exist_ok=True)
        Path(a.write_baseline).write_text(json.dumps(b, indent=1) + "\n")
        print(f"baseline written to {a.write_baseline}: {b}")
        return
    baseline = None
    if a.baseline and Path(a.baseline).exists():
        baseline = json.loads(Path(a.baseline).read_text())
    gated = a.gate_p95.split(",") if a.gate_p95 else None
    problems = check(s, baseline, a.tolerance, a.max_turn_errors, a.min_tone, a.min_outcome, gated)
    s["gate"] = {"passed": not problems, "problems": problems,
                 "baseline": baseline and baseline.get("from_run")}
    Path(a.summary).write_text(json.dumps(s, indent=1))
    from qa.report import markdown
    md = markdown(s)
    Path(a.summary).with_suffix(".md").write_text(md)
    run_md = ROOT / "reports" / s["run_id"] / "summary.md"
    if run_md.parent.exists():
        run_md.write_text(md)
    if problems:
        print("\n".join(problems))
        print(f"\nGATE FAILED: {len(problems)} problem(s)")
        sys.exit(1)
    lat = s["latency_ms"]["speech_end_to_bot_start_ms"]
    print(f"GATE PASSED: {s['calls']} calls, 0 guardrail breaches, "
          f"{len(s['turn_taking']['issues'])} turn-taking errors, p95 response "
          f"{(lat['p95'] or 0) / 1000:.2f}s" + (f" (baseline {baseline['from_run']})" if baseline else ""))


if __name__ == "__main__":
    main()
