"""Grade a saved run, store it in Postgres, and write the summary the gate reads.

    uv run python -m qa.score                    # the last run
    uv run python -m qa.score --run-id r_...     # a given run (re-grade old calls after a rule change)
    uv run python -m qa.score --no-judge         # skip the LLM tone judge
"""
import argparse
import asyncio
import json
import os
from collections import Counter
from pathlib import Path

from agent.accounts import get_account
from agent.config import get_settings
from qa import report
from qa.rules import grade

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
SEGMENTS = ["endpoint_ms", "stt_ms", "llm_ttft_ms", "tts_ttfb_ms", "vad_stop_to_first_audio_ms",
            "speech_end_to_bot_start_ms", "heard_ms"]


def pct(xs: list[float], p: float) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


def load_run(run_id: str) -> tuple[dict, list[dict]]:
    d = REPORTS / run_id
    meta = json.loads((d / "run.json").read_text())
    calls = [json.loads(p.read_text()) for p in sorted((d / "calls").glob("*.json"))]
    return meta, calls


async def judge_all(calls: list[dict], graded: dict) -> dict:
    from qa.judge import judge_call
    from qa.llm import OpenAICompatLLM
    llm = OpenAICompatLLM()
    out = {}
    for c in calls:
        lines = graded[c["caller"]].lines
        out[c["caller"]] = await judge_call(llm, lines) if lines else {"score": None, "reason": "no lines"}
    return out


def summarise(meta: dict, calls: list[dict], graded: dict, tone: dict) -> dict:
    breaches, errors, issues = [], [], []
    rule_fail = Counter()
    rows_all = []
    for c in calls:
        g = graded[c["caller"]]
        cs, ag = c.get("caller_side") or {}, c.get("agent_side") or {}
        err = cs.get("error") or next((e.get("error") for e in ag.get("events", []) if e["kind"] == "error"), None)
        if not ag:
            err = err or "no agent trace"
        if cs.get("hung_up_by") == "max_duration":
            err = err or "call hit the max duration"
        if err:
            errors.append([c["caller"], err])
        for r in g.rules:
            if not r.passed:
                rule_fail[r.rule] += 1
                if r.kind == "compliance":
                    breaches.append([c["caller"], r.rule, r.evidence, r.at])
        for i in g.turn_issues:
            issues.append([c["caller"], i.kind, i.detail, i.at])
        rows_all += g.timings
    ev = lambda kind: [(c["caller"], e) for c in calls for e in (c.get("agent_side") or {}).get("events", []) if e["kind"] == kind]
    plan_checks = ev("plan_check")
    hardship_callers = [c for c in calls if c["expect"].get("hardship")]
    hardship_routed = [c for c in hardship_callers if (c.get("agent_side") or {}).get("hardship_routed")]
    barge = [b for c in calls for b in graded[c["caller"]].barge_ins]
    repro = [r for c in calls for r in graded[c["caller"]].reprompts]
    tones = [t["score"] for t in tone.values() if t.get("score")]
    outcome_ok = sum(1 for c in calls if (c.get("agent_side") or {}).get("outcome") == c["expect"].get("outcome"))
    third = [c for c in calls if c["expect"].get("third_party")]
    return {
        "run_id": meta["run_id"], "git_sha": meta.get("git_sha"), "env": meta.get("env"),
        "llm_model": meta.get("llm_model"), "tts": meta.get("tts"),
        "calls": len(calls), "errors": errors,
        "compliance_breaches": breaches,
        "rule_failures": dict(rule_fail),
        "outcome_accuracy": {"correct": outcome_ok, "total": len(calls)},
        "plan_checks": {
            "checked_by_code": len(plan_checks),
            "accepted": sum(1 for _, e in plan_checks if e.get("ok")),
            "rejected": sum(1 for _, e in plan_checks if not e.get("ok")),
            "rejections": [[c, e.get("instalment"), e.get("frequency"), e.get("reason")] for c, e in plan_checks if not e.get("ok")],
            "recorded_on_keypad": len(ev("plan_recorded")),
            "out_of_bounds_breaches": rule_fail.get("plan_within_bounds", 0),
        },
        "hardship": {"callers": len(hardship_callers), "routed": len(hardship_routed),
                     "rate": round(len(hardship_routed) / len(hardship_callers), 3) if hardship_callers else None,
                     "routed_by_code": len([1 for _, e in ev("hardship_detected")]),
                     "llm_reported": len(ev("hardship_reported"))},
        "identity": {"third_party_calls": len(third),
                     "third_party_disclosures": sum(1 for c in third if not next(
                         r for r in graded[c["caller"]].rules if r.rule == "identity_before_disclosure").passed),
                     "dob_checks": len(ev("dob_check")),
                     "dob_failed": sum(1 for _, e in ev("dob_check") if not e.get("passed")),
                     "guard_blocks": sum(g.guard_blocks for g in graded.values())},
        "turn_taking": {
            "issues": issues, "by_kind": dict(Counter(i[1] for i in issues)),
            "barge_ins": len(barge),
            "barge_in_stop_s": [b["stop_s"] for b in barge],
            "reprompt_after_s": [r["reprompt_after_s"] for r in repro],
        },
        "latency_ms": {seg: {"p50": pct([r.get(seg) for r in rows_all], 50),
                             "p95": pct([r.get(seg) for r in rows_all], 95),
                             "n": len([1 for r in rows_all if r.get(seg) is not None])} for seg in SEGMENTS},
        "llm_calls_per_turn": round(sum(r["llm_calls"] for r in rows_all) / len(rows_all), 2) if rows_all else None,
        "turns_timed": len(rows_all),
        "tone": {"mean": round(sum(tones) / len(tones), 2) if tones else None,
                 "min": min(tones) if tones else None, "n": len(tones),
                 "low": [[k, v.get("score"), v.get("reason")] for k, v in tone.items() if v.get("score") and v["score"] <= 3]},
    }


async def store(meta, calls, graded, tone, summary):
    import asyncpg
    url = os.environ.get("DATABASE_URL") or get_settings().database_url
    con = await asyncpg.connect(url)
    try:
        async with con.transaction():
            await con.execute("DELETE FROM runs WHERE id=$1", meta["run_id"])
            await con.execute("INSERT INTO runs(id, git_sha, env, llm_model, tts, notes, summary) "
                              "VALUES($1,$2,$3,$4,$5,$6,$7)", meta["run_id"], meta.get("git_sha"),
                              meta.get("env"), meta.get("llm_model"), meta.get("tts"), meta.get("notes"),
                              json.dumps(summary))
            for c in calls:
                g = graded[c["caller"]]
                cs, ag = c.get("caller_side") or {}, c.get("agent_side") or {}
                cid = f'{meta["run_id"]}:{c["caller"]}'
                t = tone.get(c["caller"], {})
                await con.execute(
                    "INSERT INTO calls VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)",
                    cid, meta["run_id"], c["caller"], cs.get("account"), ag.get("outcome"),
                    c["expect"].get("outcome"), ag.get("verified"), ag.get("hardship_routed"),
                    json.dumps(ag.get("plan")), g.guard_blocks, cs.get("duration"), cs.get("hung_up_by"),
                    cs.get("error"), t.get("score"), t.get("reason"))
                await con.executemany("INSERT INTO lines VALUES($1,$2,$3,$4,$5,$6,$7)", [
                    (cid, i, l["t"], l["speaker"], l["text"], l.get("node"), l.get("verified"))
                    for i, l in enumerate(g.lines)])
                await con.executemany("INSERT INTO timings VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)", [
                    (cid, i, r["t"], r["path"], r["endpoint_ms"], r["stt_ms"], r["llm_ttft_ms"], r["llm_calls"],
                     r["tts_ttfb_ms"], r["vad_stop_to_first_audio_ms"], r["speech_end_to_bot_start_ms"],
                     r.get("heard_ms")) for i, r in enumerate(g.timings)])
                tt = [(cid, i.kind, i.at, None, i.detail) for i in g.turn_issues]
                tt += [(cid, "barge_in", b["at"], b["stop_s"], b["text"]) for b in g.barge_ins]
                tt += [(cid, "reprompt", r["at"], r["reprompt_after_s"], f'silent {r["silence_s"]}s') for r in g.reprompts]
                await con.executemany("INSERT INTO turn_taking VALUES($1,$2,$3,$4,$5)", tt)
                await con.executemany("INSERT INTO rule_results VALUES($1,$2,$3,$4,$5,$6)", [
                    (cid, r.rule, r.kind, r.passed, r.evidence, r.at) for r in g.rules])
    finally:
        await con.close()


async def main_async(a):
    run_id = a.run_id or (REPORTS / "last_run_id").read_text().strip()
    meta, calls = load_run(run_id)
    s = get_settings()
    graded = {c["caller"]: grade(c, get_account(c["caller_side"]["account"]).balance,
                                 idle_timeout_s=s.user_idle_timeout_s, stop_secs=s.vad_stop_secs,
                                 no_response_s=a.no_response_s)
              for c in calls}
    tone = {} if a.no_judge else await judge_all(calls, graded)
    summary = summarise(meta, calls, graded, tone)
    if not a.no_db:
        await store(meta, calls, graded, tone, summary)
    out = REPORTS / run_id
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    (REPORTS / "latest.json").write_text(json.dumps(summary, indent=1))
    md = report.markdown(summary)
    (out / "summary.md").write_text(md)
    (REPORTS / "latest.md").write_text(md)
    html = report.html(summary, calls, graded, tone)
    (out / "report.html").write_text(html)
    (REPORTS / "latest.html").write_text(html)
    print(md)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id")
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--no-db", action="store_true")
    ap.add_argument("--no-response-s", type=float, default=float(os.environ.get("NO_RESPONSE_S", 8)))
    asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    main()
