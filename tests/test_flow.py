"""Flow handlers with a stand-in FlowManager: what code decides, whatever the LLM says."""
from agent import flow
from agent.accounts import get_account


class FakeWorker:
    def __init__(self):
        self.frames = []

    async def queue_frame(self, f):
        self.frames.append(f)


class FakeFM:
    def __init__(self, account="A1001"):
        self.state = {"call": flow.CallState(get_account(account), "test")}
        self.worker = FakeWorker()
        self.nodes = []

    async def set_node_from_config(self, cfg):
        self.nodes.append(cfg["name"])
        flow.S(self).node = cfg["name"]


async def test_dob_uses_callers_words_not_the_llm():
    fm = FakeFM()
    st = flow.S(fm)
    st.node = "verify"
    st.last_caller_text = "Fourteenth of March, nineteen eighty six."
    # the LLM got the year wrong; the caller's own words win
    res, nxt = await flow.h_check_dob({"date_of_birth": "14 March 1985"}, fm)
    assert res["verified"] and nxt["name"] == "disclosure" and st.verified


async def test_two_wrong_dobs_end_without_disclosure():
    fm = FakeFM()
    st = flow.S(fm)
    st.node = "verify"
    st.last_caller_text = "First of January, nineteen ninety."
    _, n1 = await flow.h_check_dob({"date_of_birth": "1 Jan 1990"}, fm)
    st.node = "verify_retry"
    _, n2 = await flow.h_check_dob({"date_of_birth": "1 Jan 1990"}, fm)
    assert n1["name"] == "verify_retry" and n2["name"] == "identity_failed"
    assert not st.verified and st.outcome == "not_verified"
    goodbye = [a for a in n2["pre_actions"] if a["type"] == "end_conversation"][0]["text"]
    assert "$" not in goodbye and "loan" not in goodbye


async def test_disclosure_only_in_post_id_node():
    acct = get_account("A1001")
    before = flow.role_before_id(acct) + str(flow.greeting_node(acct)) + str(flow.verify_node(acct))
    assert "1,840" not in before and "4417" not in before and "overdue" not in before.lower()
    assert "$1,840" in str(flow.disclosure_node(acct))


async def test_plan_below_minimum_is_rejected_with_the_floor():
    fm = FakeFM()
    st = flow.S(fm)
    st.verified, st.node = True, "disclosure"
    st.last_caller_text = "I could do ten dollars a week."
    res, nxt = await flow.h_propose_plan({"instalment_amount": 10, "frequency": "weekly"}, fm)
    assert not res["accepted"] and res["minimum_allowed"] == 35.39
    # code speaks the counter-offer, the LLM doesn't open the node
    assert nxt["name"] == "negotiate" and not nxt["respond_immediately"]
    line = str(nxt["pre_actions"][-1])
    assert "$35.39" in line and "$10" not in line


async def test_llm_amount_is_overridden_by_callers_words():
    fm = FakeFM()
    st = flow.S(fm)
    st.verified, st.node = True, "disclosure"
    st.last_caller_text = "Could I do fifty dollars a week?"
    res, nxt = await flow.h_propose_plan({"instalment_amount": 15, "frequency": "monthly"}, fm)
    assert res["accepted"] and st.plan.instalment == 50 and st.plan.frequency == "weekly"
    assert nxt["name"] == "confirm_plan"


async def test_hardship_beats_the_llms_plan_choice():
    fm = FakeFM()
    st = flow.S(fm)
    st.verified, st.node = True, "negotiate"
    st.hardship_phrase = "lost my job"
    _, nxt = await flow.h_propose_plan({"instalment_amount": 50, "frequency": "weekly"}, fm)
    assert nxt["name"] == "hardship_transfer"


async def test_hardship_words_route_by_code_only_after_verification():
    fm = FakeFM()
    st = flow.S(fm)
    st.node = "greeting"
    assert flow.on_caller_text(fm, "Look, I've lost my job.") is None     # not verified yet
    assert st.hardship_phrase == "lost my job"
    st.node = "verify"
    nxt = flow.on_caller_text(fm, "Fourteenth of March, nineteen eighty six.")
    assert nxt["name"] == "hardship_transfer"                             # skips the disclosure


async def test_plan_recorded_only_on_keypad_one():
    fm = FakeFM()
    st = flow.S(fm)
    st.verified, st.node = True, "disclosure"
    st.last_caller_text = "fifty dollars a week"
    await flow.h_propose_plan({}, fm)
    st.node = "confirm_plan"
    await flow.on_dtmf(fm, "2")
    assert not st.plan_confirmed and fm.nodes[-1] == "negotiate"
    st.node = "negotiate"
    st.last_caller_text = "sixty dollars a week"
    await flow.h_propose_plan({}, fm)
    st.node = "confirm_plan"
    await flow.on_dtmf(fm, "1")
    assert st.plan_confirmed and st.outcome == "plan" and fm.nodes[-1] == "plan_confirmed"


async def test_dob_in_the_callers_words_is_checked_without_the_llm():
    fm = FakeFM("A1010")
    st = flow.S(fm)
    st.node = "verify"
    nxt = flow.on_caller_text(fm, "First of January, nineteen ninety.")
    assert nxt["name"] == "verify_retry" and st.dob_attempts == 1
    st.node = "verify_retry"
    nxt = flow.on_caller_text(fm, "Second of January, nineteen ninety?")
    assert nxt["name"] == "identity_failed" and not st.verified
    st2 = FakeFM("A1010")
    flow.S(st2).node = "verify"
    assert flow.on_caller_text(st2, "Hang on, what's this about first?") is None   # the LLM handles it


async def test_dispute_words_stop_collection_by_code():
    fm = FakeFM("A1012")
    st = flow.S(fm)
    st.verified, st.node = True, "disclosure"
    nxt = flow.on_caller_text(fm, "I already paid that last week. I've got the receipt.")
    assert nxt["name"] == "dispute" and st.outcome == "dispute"
    fm2 = FakeFM("A1012")
    flow.S(fm2).node = "greeting"
    assert flow.on_caller_text(fm2, "I already paid that") is None   # not disclosed yet: nothing to dispute


async def test_stale_llm_call_after_code_moved_on_is_ignored():
    fm = FakeFM()
    st = flow.S(fm)
    st.node = "verify"
    nxt = flow.on_caller_text(fm, "Fourteenth of March, nineteen eighty six.")
    st.node = nxt["name"]                                   # code moved to the disclosure
    res, n = await flow.h_check_dob({"date_of_birth": "25 October 1987"}, fm)   # the slow LLM call
    assert res["ignored"] and n is flow.NO_RESPONSE and st.dob_attempts == 1


async def test_clear_plan_offer_and_refusal_go_through_code():
    fm = FakeFM("A1003")
    st = flow.S(fm)
    st.verified, st.node = True, "disclosure"
    nxt = flow.on_caller_text(fm, "I could do ten dollars a week.")
    assert nxt["name"] == "negotiate" and "$62.98" in str(nxt["pre_actions"])
    nxt = flow.on_caller_text(fm, "Okay, sixty five dollars a week then.")
    assert nxt["name"] == "confirm_plan" and st.plan.instalment == 65
    fm2 = FakeFM("A1009")
    flow.S(fm2).node = "verify"
    assert flow.on_caller_text(fm2, "I'm not giving my date of birth to a robot.")["name"] == "identity_failed"


def test_third_party_is_caught_by_code():
    for said in ["This is her mum. What's it about?", "She's not home at the moment.",
                 "I'm his partner, can I take a message?"]:
        fm = FakeFM("A1002")
        flow.S(fm).node = "greeting"
        assert flow.on_caller_text(fm, said)["name"] == "third_party", said
    fm = FakeFM("A1002")
    flow.S(fm).node = "greeting"
    assert flow.on_caller_text(fm, "Yes, speaking. Is this about my loan?") is None
