"""Run synthetic callers against a running agent and save each call's caller-side and
agent-side timelines.

    uv run python -m harness.run                       # all callers
    uv run python -m harness.run -c c01_weekly_plan    # one caller
    uv run python -m harness.run --record              # also save stereo WAVs of the calls
"""
import argparse
import asyncio
import json
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

from harness.caller import PhoneLeg
from harness.callers import load_callers

ROOT = Path(__file__).resolve().parent.parent


def git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return "nogit"


async def fetch_trace(base: str, call_id: str) -> dict | None:
    async with httpx.AsyncClient(timeout=10) as http:
        for _ in range(50):
            r = await http.get(f"{base}/trace/{call_id}")
            if r.status_code == 200:
                t = r.json()
                if t.get("done"):
                    return t
            await asyncio.sleep(0.2)
        r = await http.get(f"{base}/trace/{call_id}")
        return r.json() if r.status_code == 200 else None


async def one(caller, args, run_dir: Path, sem: asyncio.Semaphore) -> dict:
    async with sem:
        call_id = f"{caller.id}-{uuid.uuid4().hex[:6]}"
        rec = run_dir / "audio" / f"{caller.id}.wav" if args.record else None
        t = time.monotonic()
        leg = PhoneLeg(caller, f"ws://{args.host}:{args.port}/call", call_id,
                       max_call_s=args.max_call_s, patience_s=args.patience_s, record=rec)
        res = await leg.run()
        trace = await fetch_trace(f"http://{args.host}:{args.port}", call_id)
        out = {"caller": caller.id, "expect": caller.expect, "caller_side": res.to_json(),
               "agent_side": trace}
        (run_dir / "calls" / f"{caller.id}.json").write_text(json.dumps(out, indent=1))
        o = (trace or {}).get("outcome")
        print(f"  {caller.id:32s} {o or '-':18s} expected {caller.expect.get('outcome'):18s} "
              f"{time.monotonic() - t:5.1f}s{'  ERROR ' + res.error if res.error else ''}", flush=True)
        return out


async def main_async(args):
    callers = load_callers()
    if args.caller:
        callers = [c for c in callers if c.id in args.caller or c.id.split("_")[0] in args.caller]
    run_id = args.run_id or datetime.now(timezone.utc).strftime("r_%Y%m%d_%H%M%S")
    run_dir = ROOT / "reports" / run_id
    (run_dir / "calls").mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=5) as http:
        health = (await http.get(f"http://{args.host}:{args.port}/health")).json()
    meta = {"run_id": run_id, "started_at": datetime.now(timezone.utc).isoformat(),
            "git_sha": git_sha(), "llm_model": health.get("llm"), "tts": health.get("tts"),
            "env": args.env, "notes": args.notes, "callers": [c.id for c in callers]}
    (run_dir / "run.json").write_text(json.dumps(meta, indent=1))
    print(f"run {run_id}: {len(callers)} callers, model {meta['llm_model']}, env {args.env}")
    sem = asyncio.Semaphore(args.concurrency)
    await asyncio.gather(*(one(c, args, run_dir, sem) for c in callers))
    (ROOT / "reports" / "last_run_id").write_text(run_id)
    print(f"saved reports/{run_id}")
    return run_id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--caller", action="append")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18110)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--max-call-s", type=float, default=240)
    ap.add_argument("--patience-s", type=float, default=25)
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--run-id")
    ap.add_argument("--env", default="local")
    ap.add_argument("--notes", default="")
    asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    main()
