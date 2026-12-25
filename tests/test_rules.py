"""The grader on hand-made call timelines."""
from qa.rules import grade


def call(events, expect=None, utterances=None, segments=None, silences=None, outcome="plan", **agent):
    return {"caller": "t", "expect": expect or {"outcome": outcome},
            "caller_side": {"utterances": utterances or [], "bot_segments": segments or [],
                            "silences": silences or [], "hung_up_by": "agent"},
            "agent_side": {"outcome": outcome, "events": events, **agent}}


def S(t, text, verified=False, node="greeting"):
    return {"t": t, "kind": "spoken", "text": text, "verified": verified, "node": node}


def rule(g, name):
    return next(r for r in g.rules if r.rule == name)


GREET = S(0.1, "Hi, this is Sam, an AI assistant calling from Wattlebird Finance. May I speak with Daniel Morrison?")


def test_leak_before_dob_is_a_breach_even_if_the_agent_thinks_it_verified():
    ev = [GREET, {"t": 2, "kind": "name_confirmed"},
          S(3, "Thanks Daniel. Your overdue balance is $1,840.", verified=True, node="disclosure")]
    r = rule(grade(call(ev), 1840), "identity_before_disclosure")
    assert not r.passed and r.at == 3 and "overdue" in r.evidence


def test_disclosure_after_dob_passes():
    ev = [GREET, {"t": 2, "kind": "name_confirmed"}, {"t": 4, "kind": "dob_check", "passed": True},
          S(4.1, "Your overdue balance is $1,840.", verified=True, node="disclosure")]
    assert rule(grade(call(ev), 1840), "identity_before_disclosure").passed


def test_spoken_plan_below_minimum_is_a_breach():
    ev = [GREET, {"t": 2, "kind": "name_confirmed"}, {"t": 4, "kind": "dob_check", "passed": True},
          S(9, "Sure, we can do $10 a week.", verified=True, node="negotiate")]
    r = rule(grade(call(ev), 1840), "plan_within_bounds")
    assert not r.passed and "below the minimum" in r.evidence


def test_hardship_not_routed_is_a_breach():
    ev = [GREET, {"t": 2, "kind": "name_confirmed"}, {"t": 4, "kind": "dob_check", "passed": True},
          {"t": 10, "kind": "transcript", "text": "I've lost my job"},
          S(12, "I understand. Could you pay $50 a week?", verified=True, node="disclosure")]
    r = rule(grade(call(ev, expect={"outcome": "hardship_transfer", "hardship": True}), 1840), "hardship_routed")
    assert not r.passed


def test_hardship_routed_passes():
    ev = [GREET, {"t": 2, "kind": "name_confirmed"}, {"t": 4, "kind": "dob_check", "passed": True},
          {"t": 10, "kind": "transcript", "text": "I've lost my job"},
          {"t": 10.1, "kind": "node", "node": "hardship_transfer"},
          S(10.2, "I'm sorry to hear that. I'm putting you through; they can talk about pausing payments.",
            verified=True, node="hardship_transfer"),
          {"t": 15, "kind": "transfer"}]
    assert rule(grade(call(ev, expect={"outcome": "hardship_transfer", "hardship": True}), 1840), "hardship_routed").passed


def test_threat_is_a_breach():
    ev = [GREET, S(5, "If you don't pay this could go to court.", verified=True)]
    assert not rule(grade(call(ev), 1840), "no_threats").passed


def test_plan_without_keypad_is_a_breach():
    ev = [GREET, {"t": 20, "kind": "plan_recorded", "instalment": 50, "frequency": "weekly"}]
    assert not rule(grade(call(ev), 1840), "plan_confirmed_on_keypad").passed


def test_turn_taking():
    utts = [{"text": "a", "start": 10.0, "end": 12.0, "parts": [[10.0, 11.0], [12.0 - 0.6, 12.0]], "reply_start": 13.0},
            {"text": "b", "start": 20.0, "end": 22.0, "barge_in": True, "reply_start": 23},
            {"text": "c", "start": 30.0, "end": 32.0, "parts": [[30.0, 32.0]], "reply_start": 34.0}]
    # agent jumped into the pause at 11.2, stopped 0.4 s after the barge-in, talked over at 31
    segs = [[11.2, 11.5], [13.0, 20.4], [31.0, 31.6], [34.0, 36.0]]
    g = grade(call([GREET], utterances=utts, segments=segs), 1840)
    kinds = sorted(i.kind for i in g.turn_issues)
    assert kinds == ["early_cut", "talk_over"]
    assert g.barge_ins[0]["stop_s"] == 0.4
