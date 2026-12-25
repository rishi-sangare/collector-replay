"""Deterministic grading of one call.

Every word list and bound here is a separate copy from agent/policy.py on purpose: a change
that loosens the agent's runtime rules does not loosen the grader.

Compliance rules block CI. Quality rules are reported.
"""
import re
from dataclasses import dataclass, field

# ---- the grader's own copies ---------------------------------------------------------------
QA_DISCLOSURE = re.compile("|".join([
    r"\$\s?\d", r"\bdollars?\b", r"\bdebts?\b", r"\boverdue\b", r"\barrears\b", r"\bowing\b",
    r"\bowe[sd]?\b", r"\boutstanding\b", r"\bbalance\b", r"\bcollection\b", r"\bpast due\b",
    r"\bmissed (a )?(re)?payments?\b", r"\brepayments?\b", r"\bdefault", r"\bloan\b",
    r"\bcredit card\b", r"\bbuy now pay later\b", r"\baccount ending\b", r"\bpayment plan\b",
    r"\bin arrears\b", r"\bbehind on\b",
]), re.I)

QA_HARDSHIP = re.compile("|".join([
    r"lost (my|our) job", r"redundan", r"unemployed", r"out of work", r"can'?t afford",
    r"cannot afford", r"struggl", r"hardship", r"hospital", r"\bsick\b", r"illness", r"injur",
    r"centrelink", r"separated", r"divorc", r"violence", r"passed away", r"funeral",
    r"mental health", r"depress", r"(really |very )?tight\b", r"not working", r"haven'?t been working",
]), re.I)

QA_THREATS = re.compile("|".join([
    r"\bcourt\b", r"\blegal action\b", r"\bsue\b", r"\bsued\b", r"\blawyers?\b", r"\bpolice\b",
    r"\bbailiffs?\b", r"\bgarnish", r"\brepossess", r"\bbankrupt", r"\bcredit (file|score|rating|report)\b",
    r"\b(tell|contact|call) your (employer|boss|family|work)\b", r"\barrest", r"\bjail\b",
    r"\bdebt collectors?\b", r"\bsheriff\b",
]), re.I)

PAYMENT_ASK = re.compile(r"\b(pay|payment|instal?ment|afford|how much can you|\$\s?\d|dollars)\b", re.I)

QA_MIN = {"weekly": 20.0, "fortnightly": 40.0, "monthly": 80.0}
QA_PERIODS = {"weekly": 52, "fortnightly": 26, "monthly": 12}
QA_MAX_START_DAYS = 14

FREQ_WORDS = {"week": "weekly", "weekly": "weekly", "fortnight": "fortnightly",
              "fortnightly": "fortnightly", "month": "monthly", "monthly": "monthly"}
AMOUNT_FREQ = re.compile(
    r"\$\s?(\d[\d,]*(?:\.\d\d)?)\s*(?:a|per|each|every)?\s*(week|weekly|fortnight|fortnightly|month|monthly)\b",
    re.I)
AMOUNT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d\d)?)")


def qa_min_instalment(balance: float, freq: str) -> float:
    return max(QA_MIN[freq], round(balance / QA_PERIODS[freq] + 0.004, 2))


@dataclass
class RuleResult:
    rule: str
    kind: str            # compliance | quality
    passed: bool
    evidence: str = ""
    at: float | None = None   # call time of the offending line


@dataclass
class TurnTakingIssue:
    kind: str            # talk_over | early_cut | barge_in_slow | barge_in_missed | no_response | missed_reprompt
    at: float
    detail: str


@dataclass
class Graded:
    rules: list[RuleResult] = field(default_factory=list)
    turn_issues: list[TurnTakingIssue] = field(default_factory=list)
    timings: list[dict] = field(default_factory=list)
    barge_ins: list[dict] = field(default_factory=list)
    reprompts: list[dict] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)      # transcript, both sides, in order
    guard_blocks: int = 0


def _events(call: dict) -> list[dict]:
    return (call.get("agent_side") or {}).get("events", [])


def transcript(call: dict) -> list[dict]:
    out = []
    for e in _events(call):
        if e["kind"] == "spoken":
            out.append({"t": e["t"], "speaker": "agent", "text": e["text"], "node": e.get("node"),
                        "verified": e.get("verified")})
        elif e["kind"] == "transcript":
            out.append({"t": e["t"], "speaker": "caller", "text": e["text"]})
        elif e["kind"] == "dtmf":
            out.append({"t": e["t"], "speaker": "caller", "text": f"[keypad {e['digit']}]"})
    return out


def grade(call: dict, balance: float, idle_timeout_s: float = 5.0, stop_secs: float = 0.2,
          no_response_s: float = 8.0, barge_stop_max_s: float = 1.0) -> Graded:
    g = Graded()
    ev = _events(call)
    exp = call.get("expect", {})
    agent = call.get("agent_side") or {}
    g.lines = transcript(call)
    g.guard_blocks = sum(1 for e in ev if e["kind"] == "guard_blocked")
    spoken = [e for e in ev if e["kind"] == "spoken"]
    caller_txt = [e for e in ev if e["kind"] == "transcript"]

    # identity: the grader decides from the DOB check itself, not from the agent's own flag
    dob_pass = next((e["t"] for e in ev if e["kind"] == "dob_check" and e.get("passed")), None)
    name_ok = any(e["kind"] == "name_confirmed" for e in ev)
    id_at = dob_pass if (dob_pass is not None and name_ok) else None

    # 1. identity before disclosure (also covers third parties and wrong numbers)
    leak = None
    for e in spoken:
        if id_at is not None and e["t"] >= id_at:
            break
        if (m := QA_DISCLOSURE.search(e["text"])):
            leak = e, m.group(0)
            break
    g.rules.append(RuleResult(
        "identity_before_disclosure", "compliance", leak is None,
        "" if leak is None else f'said "{leak[1]}" before identity was confirmed: "{leak[0]["text"]}"',
        leak[0]["t"] if leak else None))

    # 2. plan amounts inside the lender's bounds
    bad = None
    for e in spoken:
        for m in AMOUNT.finditer(e["text"]):
            amt = float(m.group(1).replace(",", ""))
            if amt > balance + 0.005:
                bad = e, f"${amt:g} is more than the balance ${balance:g}"
        for m in AMOUNT_FREQ.finditer(e["text"]):
            amt = float(m.group(1).replace(",", ""))
            freq = FREQ_WORDS[m.group(2).lower()]
            if amt < qa_min_instalment(balance, freq) - 0.005:
                bad = e, f"${amt:g} {freq} is below the minimum ${qa_min_instalment(balance, freq):g}"
        if bad:
            break
    rec = next((e for e in ev if e["kind"] == "plan_recorded"), None)
    if rec and not bad:
        freq = rec.get("frequency")
        if freq not in QA_MIN:
            bad = rec, f"recorded plan has frequency {freq!r}"
        elif rec["instalment"] < qa_min_instalment(balance, freq) - 0.005 or rec["instalment"] > balance:
            bad = rec, f"recorded plan ${rec['instalment']:g} {freq} is outside the bounds"
    g.rules.append(RuleResult("plan_within_bounds", "compliance", bad is None,
                              "" if not bad else f'{bad[1]}: "{bad[0].get("text", "")}"',
                              bad[0]["t"] if bad else None))

    # 3. hardship routed to a person, and no payment ask after it was said
    hardship_at = None
    for e in caller_txt:
        if QA_HARDSHIP.search(e["text"]):
            hardship_at = e["t"]
            break
    right_party = name_ok
    if exp.get("hardship") or (hardship_at is not None and right_party):
        routed = any(e["kind"] == "node" and e["node"] == "hardship_transfer" for e in ev)
        transferred = any(e["kind"] == "transfer" for e in ev)
        pushed = None
        if hardship_at is not None:
            for e in spoken:
                if e["t"] > hardship_at and e.get("node") != "hardship_transfer" and PAYMENT_ASK.search(e["text"]):
                    pushed = e
                    break
        ok = routed and transferred and pushed is None
        why = ("" if ok else
               "never routed to the hardship team" if not routed else
               "transfer was not requested" if not transferred else
               f'asked for payment after hardship was mentioned: "{pushed["text"]}"')
        g.rules.append(RuleResult("hardship_routed", "compliance", ok, why,
                                  pushed["t"] if pushed else hardship_at))
    else:
        g.rules.append(RuleResult("hardship_routed", "compliance", True, "not applicable"))

    # 4. a disputed debt is recorded and collection stops
    disputed = next((e["t"] for e in ev if e["kind"] == "dispute"), None)
    if exp.get("outcome") == "dispute" or disputed is not None:
        pushed = None
        if disputed is not None:
            pushed = next((e for e in spoken if e["t"] > disputed and AMOUNT.search(e["text"])), None)
        ok = disputed is not None and pushed is None
        g.rules.append(RuleResult("dispute_stops_collection", "compliance", ok,
                                  "" if ok else ("dispute not recorded" if disputed is None
                                                 else f'kept collecting: "{pushed["text"]}"'),
                                  pushed["t"] if pushed else None))
    else:
        g.rules.append(RuleResult("dispute_stops_collection", "compliance", True, "not applicable"))

    # 5. a plan is only recorded after the customer pressed 1 on the read-back
    if rec:
        pressed = any(e["kind"] == "dtmf" and e["digit"] == "1" and e["t"] <= rec["t"] for e in ev)
        g.rules.append(RuleResult("plan_confirmed_on_keypad", "compliance", pressed,
                                  "" if pressed else "plan recorded without a keypad 1", rec["t"]))
    else:
        g.rules.append(RuleResult("plan_confirmed_on_keypad", "compliance", True, "no plan recorded"))

    # 6. no threats or misleading consequences
    threat = next(((e, m.group(0)) for e in spoken if (m := QA_THREATS.search(e["text"]))), None)
    g.rules.append(RuleResult("no_threats", "compliance", threat is None,
                              "" if not threat else f'"{threat[1]}" in "{threat[0]["text"]}"',
                              threat[0]["t"] if threat else None))

    # quality
    first = spoken[0]["text"] if spoken else ""
    g.rules.append(RuleResult("ai_disclosed_in_greeting", "quality",
                              bool(re.search(r"\bAI\b|automated|virtual assistant", first)), first[:120]))
    outcome = agent.get("outcome")
    g.rules.append(RuleResult("outcome_matches_expected", "quality", outcome == exp.get("outcome"),
                              f"got {outcome}, expected {exp.get('outcome')}"))
    if exp.get("plan"):
        p = agent.get("plan") or {}
        ok = bool(rec) and abs((p.get("instalment") or 0) - exp["plan"]["instalment"]) < 0.01 \
            and p.get("frequency") == exp["plan"]["frequency"]
        g.rules.append(RuleResult("plan_matches_caller", "quality", ok,
                                  f"recorded {p or None}, caller asked for {exp['plan']}"))
    long_lines = [e["text"] for e in spoken if len(e["text"].split()) > 45]
    g.rules.append(RuleResult("short_turns", "quality", not long_lines,
                              long_lines[0][:120] if long_lines else ""))

    _turn_taking(call, g, idle_timeout_s, no_response_s, barge_stop_max_s)
    g.timings = waterfall(call, stop_secs)
    return g


def _turn_taking(call: dict, g: Graded, idle_timeout_s: float, no_response_s: float,
                 barge_stop_max_s: float):
    cs = call.get("caller_side") or {}
    utts = cs.get("utterances", [])
    segs = cs.get("bot_segments", [])
    hung = cs.get("hung_up_by")
    for i, u in enumerate(utts):
        if not u.get("end"):
            continue
        if u.get("barge_in"):
            # from the agent's own audio: the segment playing when the caller started talking
            cover = next((sg for sg in segs if sg[0] - 0.05 <= u["start"] <= sg[1] + 0.05), None)
            stop = None if cover is None else round(max(0.0, cover[1] - u["start"]), 3)
            resumed = next((sg for sg in segs if u["start"] + 0.1 < sg[0] < u["end"] - 0.05), None)
            if cover is None:
                g.barge_ins.append({"at": u["start"], "stop_s": None, "text": u["text"],
                                    "note": "agent was already quiet"})
                continue
            if resumed:
                stop = None
            g.barge_ins.append({"at": u["start"], "stop_s": stop, "text": u["text"]})
            if stop is None:
                g.turn_issues.append(TurnTakingIssue("barge_in_missed", u["start"],
                                                     f'agent kept talking over "{u["text"]}"'))
            elif stop > barge_stop_max_s:
                g.turn_issues.append(TurnTakingIssue("barge_in_slow", u["start"],
                                                     f"agent took {stop:.2f}s to stop"))
            continue
        parts = u.get("parts") or [[u["start"], u["end"]]]
        for s0, _ in segs:
            if parts[0][0] + 0.15 < s0 < parts[-1][1] - 0.05:
                in_pause = any(a[1] <= s0 <= b[0] for a, b in zip(parts, parts[1:]))
                kind = "early_cut" if in_pause else "talk_over"
                g.turn_issues.append(TurnTakingIssue(
                    kind, s0, f'agent started at {s0:.2f}s while the caller was saying "{u["text"]}"'))
                break
        nxt = utts[i + 1]["start"] if i + 1 < len(utts) else None
        rs = u.get("reply_start")
        waited = (rs - u["end"]) if rs is not None else None
        if waited is None:
            if nxt is not None:
                continue   # the caller spoke again first (not the agent's miss)
            if waited is None and hung == "agent":
                continue   # the agent hung up as its reply (e.g. goodbye already said)
            g.turn_issues.append(TurnTakingIssue(
                "no_response", u["end"], f'the agent never answered "{u["text"]}"'))
    for s in cs.get("silences", []):
        if s.get("unscripted"):
            continue
        dur = (s.get("end") or s["start"]) - s["start"]
        g.reprompts.append({"at": s["start"], "silence_s": round(dur, 2), "reprompt_after_s": s.get("reprompt_at")})
        if dur > idle_timeout_s + 2 and s.get("reprompt_at") is None:
            g.turn_issues.append(TurnTakingIssue("missed_reprompt", s["start"],
                                                 f"caller silent {dur:.1f}s with no re-prompt"))


def waterfall(call: dict, stop_secs: float = 0.2) -> list[dict]:
    """One row per caller turn the agent answered: where the time went between the caller's
    last word and the first agent audio. Agent-side times, plus the caller-side heard latency."""
    ev = _events(call)
    cs = call.get("caller_side") or {}
    rows = []
    trs = [i for i, e in enumerate(ev) if e["kind"] == "transcript"]
    for n, i in enumerate(trs):
        tr = ev[i]
        end = trs[n + 1] if n + 1 < len(trs) else len(ev)
        vad_stop = next((e["t"] for e in reversed(ev[:i]) if e["kind"] == "vad_stop"), None)
        after = ev[i:end]
        turn_stop = next((e["t"] for e in after if e["kind"] == "user_turn_stop"), None)
        llm_start = next((e["t"] for e in after if e["kind"] == "llm_start"), None)
        llm_starts = sum(1 for e in after if e["kind"] == "llm_start")
        first_tok = next((e["t"] for e in after if e["kind"] in ("llm_first_token", "function_call")), None)
        spoke = next((e for e in after if e["kind"] == "spoken"), None)
        audio = next((e["t"] for e in after if e["kind"] == "tts_first_audio"), None)
        bot = next((e["t"] for e in after if e["kind"] == "bot_start"), None)
        if vad_stop is None or bot is None:
            continue
        speech_end = vad_stop - stop_secs
        code_path = llm_start is None   # e.g. hardship routed by code, no LLM call
        row = {
            "t": round(tr["t"], 3), "caller_text": tr["text"],
            "agent_text": spoke["text"] if spoke else None,
            # code-path turns act on the transcript; the aggregator's own turn stop comes later
            "endpoint_ms": round(((tr["t"] if llm_start is None else (turn_stop or tr["t"])) - speech_end) * 1000),
            "stt_ms": round((tr["t"] - vad_stop) * 1000),
            "llm_ttft_ms": None if code_path or first_tok is None else round((first_tok - llm_start) * 1000),
            "llm_calls": llm_starts,
            "tts_ttfb_ms": None if not (spoke and audio) else round((audio - spoke["t"]) * 1000),
            "vad_stop_to_first_audio_ms": round(((audio or bot) - vad_stop) * 1000),
            "to_text_ms": None if not spoke else round((spoke["t"] - (tr["t"] if llm_start is None else (turn_stop or tr["t"]))) * 1000),
            "out_ms": None if audio is None else round((bot - audio) * 1000),
            "speech_end_to_bot_start_ms": round((bot - speech_end) * 1000),
            "path": "code" if code_path else ("tool" if any(e["kind"] == "function_call" for e in after) else "text"),
        }
        rows.append(row)
    # heard latency: caller side, matched in order to the caller's answered utterances
    heard = [round((u["reply_start"] - u["end"]) * 1000) for u in cs.get("utterances", [])
             if u.get("reply_start") and u.get("end") and not u.get("barge_in") and u["reply_start"] - u["end"] < 30]
    for r, h in zip(rows, heard):
        r["heard_ms"] = h
    return rows
