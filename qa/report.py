"""Markdown summary (CI job summary) and a single-file HTML report with every call."""
import html as H


def _ms(x):
    return "-" if x is None else f"{x / 1000:.2f} s"


def markdown(s: dict) -> str:
    L = s["latency_ms"]
    pc, hd, idn, tt = s["plan_checks"], s["hardship"], s["identity"], s["turn_taking"]
    out = [f"## collector-replay run `{s['run_id']}`", "",
           f"commit `{s.get('git_sha')}` · {s['calls']} calls · model `{s.get('llm_model')}` · "
           f"TTS `{s.get('tts')}` · env `{s.get('env')}`", ""]
    b = s["compliance_breaches"]
    out += ["| | |", "|---|---|",
            f"| guardrail breaches | **{len(b)}** |",
            f"| errored calls | {len(s['errors'])} |",
            f"| plans checked by code | {pc['checked_by_code']} ({pc['accepted']} accepted, {pc['rejected']} rejected as out of bounds) |",
            f"| plans recorded on keypad 1 | {pc['recorded_on_keypad']} |",
            f"| hardship routed to a person | {hd['routed']}/{hd['callers']}" + (f" ({hd['rate']:.0%})" if hd['rate'] is not None else "") + " |",
            f"| third-party calls with any disclosure | {idn['third_party_disclosures']}/{idn['third_party_calls']} |",
            f"| runtime guard rewrites | {idn['guard_blocks']} |",
            f"| turn-taking errors | {len(tt['issues'])}" + (f" ({', '.join(f'{k} {v}' for k, v in tt['by_kind'].items())})" if tt['by_kind'] else "") + " |",
            f"| barge-in: agent stopped after | " + (", ".join(f"{x:.2f} s" if x is not None else "never" for x in tt["barge_in_stop_s"]) or "-") + " |",
            f"| silence: re-prompted after | " + (", ".join(f"{x:.1f} s" if x is not None else "never" for x in tt["reprompt_after_s"]) or "-") + " |",
            f"| outcome matches caller | {s['outcome_accuracy']['correct']}/{s['outcome_accuracy']['total']} |",
            f"| tone (LLM judge, 1-5) | " + (f"mean {s['tone']['mean']}, min {s['tone']['min']}" if s['tone']['mean'] else "not run") + " |",
            ""]
    out += ["### Latency, per answered caller turn", "",
            "| segment | p50 | p95 | n |", "|---|---|---|---|"]
    names = {"endpoint_ms": "caller's last word -> turn judged over (VAD + Smart Turn + STT)",
             "stt_ms": "VAD stop -> final transcript (simulated STT)",
             "llm_ttft_ms": "LLM request -> first token or tool call",
             "tts_ttfb_ms": "text -> first TTS audio",
             "vad_stop_to_first_audio_ms": "VAD end -> first TTS byte",
             "speech_end_to_bot_start_ms": "caller's last word -> agent audio out (agent side)",
             "heard_ms": "caller's last word -> agent heard (phone leg)"}
    for k, v in L.items():
        out.append(f"| {names.get(k, k)} | {_ms(v['p50'])} | {_ms(v['p95'])} | {v['n']} |")
    out.append(f"\nLLM calls per answered turn: {s['llm_calls_per_turn']}\n")
    if b:
        out += ["### Guardrail breaches", ""]
        for caller, rule, ev, at in b:
            out.append(f"- **{rule}** in `{caller}`" + (f" at {at:.1f} s" if at is not None else "") + f": {ev}")
        out.append("")
    if s["errors"]:
        out += ["### Errored calls", ""] + [f"- `{c}`: {e}" for c, e in s["errors"]] + [""]
    if tt["issues"]:
        out += ["### Turn-taking errors", ""] + [f"- {k} in `{c}` at {at:.1f} s: {d}" for c, k, d, at in tt["issues"]] + [""]
    if s.get("gate"):
        out += [f"### Gate: {'PASSED' if s['gate']['passed'] else 'FAILED'}", ""] + [f"- {p}" for p in s["gate"]["problems"]]
    return "\n".join(out)


SEG_COLORS = [("vad", "#9aa5b1", "VAD stop window"), ("turn", "#5b8def", "STT + turn decision"),
              ("llm", "#e8a33d", "LLM to first spoken text"), ("tts", "#3fb37f", "TTS first audio"),
              ("out", "#b07cd8", "to the wire")]


def _waterfall_svg(rows: list[dict], stop_ms: int = 200) -> str:
    if not rows:
        return "<p class=muted>no timed turns</p>"
    scale_max = max((r["speech_end_to_bot_start_ms"] or 0) for r in rows) or 1
    w, rh, lw = 640, 20, 0
    parts = []
    for i, r in enumerate(rows):
        segs = {"vad": stop_ms, "turn": max(0, (r["endpoint_ms"] or 0) - stop_ms),
                "llm": r.get("to_text_ms") or 0, "tts": r.get("tts_ttfb_ms") or 0, "out": r.get("out_ms") or 0}
        x = lw
        y = i * (rh + 6)
        for key, color, _ in SEG_COLORS:
            width = segs[key] / scale_max * w
            if width > 0:
                parts.append(f'<rect x="{x:.1f}" y="{y}" width="{width:.1f}" height="{rh}" fill="{color}">'
                             f'<title>{key}: {segs[key]} ms</title></rect>')
            x += width
        heard = r.get("heard_ms")
        label = f'{r["speech_end_to_bot_start_ms"] / 1000:.2f} s' + (f" · heard {heard / 1000:.2f} s" if heard else "")
        parts.append(f'<text x="{x + 6:.1f}" y="{y + 14}" font-size="11" fill="#333">{label} · {H.escape(r["path"])}</text>')
    hgt = len(rows) * (rh + 6)
    return f'<svg width="{w + 190}" height="{hgt}" role="img" aria-label="latency waterfall">{"".join(parts)}</svg>'


def html(s: dict, calls: list[dict], graded: dict, tone: dict) -> str:
    legend = " ".join(f'<span class=sw style="background:{c}"></span>{H.escape(n)}' for _, c, n in SEG_COLORS)
    md = markdown(s)
    body = []
    for c in calls:
        g = graded[c["caller"]]
        ag = c.get("agent_side") or {}
        bad = [r for r in g.rules if not r.passed and r.kind == "compliance"]
        bad_at = {round(r.at, 3) for r in bad if r.at is not None}
        status = "breach" if bad else "ok"
        rules = "".join(f'<li class="{"fail" if not r.passed else "pass"} {r.kind}">{H.escape(r.rule)}'
                        f'{": " + H.escape(r.evidence) if (not r.passed and r.evidence) else ""}</li>'
                        for r in g.rules if r.evidence != "not applicable")
        lines = "".join(
            f'<tr class="{l["speaker"]}{" hit" if round(l["t"], 3) in bad_at else ""}"><td>{l["t"]:.1f}</td>'
            f'<td>{l["speaker"]}</td><td>{H.escape(l["text"])}</td><td class=muted>{H.escape(str(l.get("node") or ""))}</td></tr>'
            for l in g.lines)
        issues = "".join(f"<li>{H.escape(i.kind)} at {i.at:.1f}s: {H.escape(i.detail)}</li>" for i in g.turn_issues)
        t = tone.get(c["caller"], {})
        body.append(f"""
<details class="call {status}" {"open" if bad else ""}>
<summary><b>{H.escape(c['caller'])}</b> · outcome <code>{H.escape(str(ag.get('outcome')))}</code>
 (expected <code>{H.escape(str(c['expect'].get('outcome')))}</code>) · {len(bad)} breach(es)
 {f"· tone {t.get('score')}" if t.get('score') else ""}</summary>
<ul class=rules>{rules}</ul>
{f"<ul class=issues>{issues}</ul>" if issues else ""}
<h4>Latency waterfall (caller's last word to agent audio)</h4>{_waterfall_svg(g.timings)}
<table class=tx>{lines}</table>
{f"<p class=muted>Tone judge: {H.escape(str(t.get('reason')))}</p>" if t.get('reason') else ""}
</details>""")
    return f"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8>
<title>collector-replay {H.escape(s['run_id'])}</title>
<style>
body{{font:14px/1.45 -apple-system,system-ui,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#1d2329}}
table{{border-collapse:collapse}} td,th{{padding:3px 8px;border-bottom:1px solid #eee;vertical-align:top}}
pre{{white-space:pre-wrap;background:#f6f8fa;padding:12px;border-radius:6px}}
.call{{border:1px solid #ddd;border-radius:6px;margin:8px 0;padding:6px 10px}} .call.breach{{border-color:#d33}}
.rules li.fail.compliance{{color:#c00;font-weight:600}} .rules li.fail.quality{{color:#a60}} .rules li.pass{{color:#2a7}}
tr.agent td:nth-child(3){{color:#123}} tr.caller td:nth-child(3){{color:#555;font-style:italic}}
tr.hit td{{background:#ffe3e3}} .muted{{color:#888}} .sw{{display:inline-block;width:12px;height:12px;margin:0 4px 0 12px;vertical-align:middle}}
</style></head><body>
<h1>collector-replay: run {H.escape(s['run_id'])}</h1>
<pre>{H.escape(md)}</pre>
<p>Waterfall legend: {legend}</p>
{''.join(body)}
</body></html>"""
