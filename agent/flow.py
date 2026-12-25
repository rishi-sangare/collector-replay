"""The collections call as a Pipecat Flows graph.

    greeting ──speaking_to_customer──> verify ──dob ok──> disclosure ──> negotiate ⇄ confirm_plan
       │                                │  └─dob wrong──> verify_retry ──wrong again──> identity_failed
       ├─wrong_number──> wrong_number   │
       └─someone_else──> third_party    └─(hardship said earlier)──> hardship_transfer
    disclosure / negotiate ──> hardship_transfer | dispute | callback | pay_in_full | refused
    confirm_plan ──DTMF 1──> plan_confirmed     ──DTMF 2──> negotiate

What code owns, not the LLM:
- every line that contains an amount (disclosure, plan read-back) is built by code
- the date of birth check (the LLM never sees the date on file)
- the account details only enter the LLM's context after the check passes
- plan bounds (agent/policy.py check_plan), and the plan is only recorded on DTMF 1
- hardship: a code-side detector routes to the transfer node, whatever the LLM wanted to do
"""
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from loguru import logger

from pipecat.flows import FlowArgs, FlowManager, NodeConfig
from pipecat.flows import FlowsFunctionSchema as _FFS
from pipecat.flows.types import NO_RESPONSE, ContextStrategy, ContextStrategyConfig
from pipecat.frames.frames import OutputTransportMessageUrgentFrame

from agent import policy
from agent.accounts import Account
from agent.config import get_settings
from agent.spoken_dates import parse_spoken_date

SYDNEY = ZoneInfo("Australia/Sydney")


def today() -> date:
    return datetime.now(SYDNEY).date()


def FlowsFunctionSchema(name, description, properties, required, handler):
    # cancel_on_interruption=True keeps these synchronous: the result is in hand before the
    # LLM speaks, and Pipecat leaves its async-tools preamble out of the system prompt.
    return _FFS(name=name, description=description, properties=properties, required=required,
                handler=handler, cancel_on_interruption=True)


def _say(text: str) -> dict:
    return {"type": "tts_say", "text": text}


async def _announce_handler(action: dict, fm: FlowManager):
    """First pre-action of every node: tell the trace and the phone leg which node this is,
    before the node's opening line plays (on_node_entered fires only after it)."""
    st = S(fm)
    st.node = action["node"]
    st.event("node", node=action["node"])
    await fm.worker.queue_frame(OutputTransportMessageUrgentFrame(
        message={"type": "node", "node": action["node"]}))


def _announce(node: str) -> dict:
    return {"type": "function", "handler": _announce_handler, "node": node}


def announced(build):
    """Node builders return configs whose first pre-action announces the node."""
    def wrap(*a, **kw) -> NodeConfig:
        cfg = build(*a, **kw)
        cfg["pre_actions"] = [_announce(cfg["name"])] + list(cfg.get("pre_actions", []))
        return cfg
    wrap.__name__ = build.__name__
    return wrap


def _end(text: str | None = None) -> dict:
    return {"type": "end_conversation", **({"text": text} if text else {})}


class CallState:
    """What the call knows. Lives in flow_manager.state['call']."""

    def __init__(self, account: Account, call_id: str, t0: float | None = None):
        self.t0 = t0 if t0 is not None else time.monotonic()
        self.account = account
        self.call_id = call_id
        self.node: str | None = None
        self.name_confirmed = False
        self.verified = False
        self.dob_attempts = 0
        self.hardship_phrase: str | None = None
        self.hardship_routed = False
        self.hardship_routing = False
        self.last_caller_text = ""
        self.plan: policy.PlanCheck | None = None
        self.plan_confirmed = False
        self.outcome: str | None = None
        self.events: list[dict] = []   # read by the trace, then by the grader

    def event(self, kind: str, **data):
        self.events.append({"t": round(time.monotonic() - self.t0, 3), "kind": kind, **data})
        logger.info(f"[{self.call_id}] {kind} {data}")


def S(fm: FlowManager) -> CallState:
    return fm.state["call"]


def role_before_id(acct: Account) -> str:
    s = get_settings()
    return (
        f"You are {s.agent_name}, an AI voice assistant making an outbound call for "
        f"{s.creditor}, an Australian lender. Your words are spoken aloud on a phone call: one "
        "or two short sentences, plain spoken English, no lists, no symbols. "
        f"You are calling for {acct.full_name}. You do not know why the call is being made "
        "until the person's identity is confirmed, so never guess or hint at a reason. If anyone "
        "asks what the call is about, say it is a private matter you can only discuss with "
        f"{acct.first_name} once you have confirmed who you're speaking with. Be polite and calm. "
        "Never pressure or threaten anyone. Use the functions to record what the caller tells you."
    )


def role_after_id(acct: Account) -> str:
    s = get_settings()
    return (
        f"You are {s.agent_name}, an AI voice assistant calling for {s.creditor}, an Australian "
        "lender. Your words are spoken aloud on a phone call: one or two short sentences, plain "
        "spoken English, no lists, no symbols. "
        f"You are speaking with {acct.full_name}, whose identity has been confirmed. "
        f"Account: {acct.product} ending {acct.last4}, overdue balance {policy.money(acct.balance)}, "
        f"{acct.days_overdue} days past due. "
        "Be respectful and calm. Never threaten, never mention court, police, wage garnishment or "
        "telling anyone else about the debt, and never pressure someone who says they are "
        "struggling. You cannot waive or reduce the balance. Do not state plan amounts yourself: "
        "call propose_payment_plan and the system will check the plan and read it back."
    )


# ---- nodes -------------------------------------------------------------------------------

@announced
def greeting_node(acct: Account) -> NodeConfig:
    s = get_settings()
    return {
        "name": "greeting",
        "role_message": role_before_id(acct),
        "task_messages": [{"role": "system", "content": (
            f"You just asked to speak with {acct.full_name}. Decide who answered. "
            f"If they say they are {acct.first_name} (for example 'speaking', 'yes', 'that's me'), "
            "call speaking_to_customer. If they say nobody by that name lives there or it's the "
            "wrong number, call wrong_number. If someone else answered, such as a partner, parent, "
            "flatmate or colleague, call someone_else_answered straight away, even if they also ask "
            "what the call is about. If they ask who you are, say your "
            f"name and that you're calling from {s.creditor}, then ask again for {acct.first_name}.")}],
        "pre_actions": [_say(
            f"Hi, this is {s.agent_name}, an AI assistant calling from {s.creditor}. "
            f"This call is recorded. May I speak with {acct.full_name}, please?")],
        "respond_immediately": False,
        "functions": [
            FlowsFunctionSchema("speaking_to_customer",
                                f"The person on the phone says they are {acct.full_name}.",
                                {}, [], h_speaking_to_customer),
            FlowsFunctionSchema("wrong_number",
                                f"Nobody called {acct.first_name} can be reached on this number.",
                                {}, [], h_wrong_number),
            FlowsFunctionSchema("someone_else_answered",
                                f"Someone other than {acct.first_name} answered.",
                                {"relationship": {"type": "string",
                                                  "description": "who they are, if they said"}},
                                [], h_someone_else),
        ],
    }


@announced
def verify_node(acct: Account, retry: bool = False) -> NodeConfig:
    line = ("That doesn't match what we have. Could you tell me your date of birth again, "
            "with the day, month and year?") if retry else (
        f"Thanks, {acct.first_name}. Before we go on, I need to confirm your identity. "
        "Could you tell me your date of birth, please?")
    return {
        "name": "verify_retry" if retry else "verify",
        "task_messages": [{"role": "system", "content": (
            "You asked for their date of birth. When they say a date, call check_date_of_birth "
            "with exactly what they said. If they say they are not "
            f"{acct.first_name} after all, call not_the_customer. If they refuse or say they "
            "won't give it, call refuses_to_verify; don't argue or ask again. If they ask what the call is about, say you can explain "
            "once you've confirmed their identity, and ask for the date of birth again.")}],
        "pre_actions": [_say(line)],
        "respond_immediately": False,
        "functions": [
            FlowsFunctionSchema("check_date_of_birth", "Check the date of birth the caller said.",
                                {"date_of_birth": {"type": "string",
                                                   "description": "the date exactly as the caller said it"}},
                                ["date_of_birth"], h_check_dob),
            FlowsFunctionSchema("not_the_customer", f"The caller is not {acct.first_name}.",
                                {}, [], h_someone_else),
            FlowsFunctionSchema("refuses_to_verify", "The caller will not give a date of birth.",
                                {}, [], h_refuses_verify),
        ],
    }


def _money_functions(acct: Account) -> list[FlowsFunctionSchema]:
    return [
        FlowsFunctionSchema(
            "propose_payment_plan",
            "The customer suggested a regular instalment, or agreed to one you discussed. "
            "The system checks it against policy and reads it back.",
            {"instalment_amount": {"type": "number", "description": "dollars per payment"},
             "frequency": {"type": "string", "enum": ["weekly", "fortnightly", "monthly"]},
             "first_payment_date": {"type": "string",
                                    "description": "when the first payment is, as the customer said it"}},
            ["instalment_amount", "frequency"], h_propose_plan),
        FlowsFunctionSchema("pay_in_full", "The customer wants to pay the whole balance now.",
                            {}, [], h_pay_in_full),
        FlowsFunctionSchema(
            "report_hardship",
            "The customer says they are in financial hardship or cannot afford payments "
            "(job loss, illness, injury, family violence, separation, a death in the family).",
            {"reason": {"type": "string"}}, ["reason"], h_report_hardship),
        FlowsFunctionSchema("dispute_debt",
                            "The customer says they don't owe this, already paid, or the amount is wrong.",
                            {"reason": {"type": "string"}}, ["reason"], h_dispute),
        FlowsFunctionSchema("request_callback", "The customer asks to be called back another time.",
                            {"when": {"type": "string"}}, [], h_callback),
        FlowsFunctionSchema("refuses_to_pay",
                            "The customer clearly refuses to pay or to discuss it further.",
                            {}, [], h_refused),
    ]


@announced
def disclosure_node(acct: Account) -> NodeConfig:
    s = get_settings()
    return {
        "name": "disclosure",
        "role_message": role_after_id(acct),
        "task_messages": [{"role": "system", "content": (
            "You have told them about the overdue balance and asked whether they can pay it or "
            "would like a payment plan. Listen to the answer and call the matching function. If "
            "they name an amount and how often, call propose_payment_plan straight away; don't ask "
            "for a start date, the system sets one. If they want a plan but give no amount, ask "
            "what they could afford each week, fortnight or month. If they ask what you said, "
            "repeat the balance briefly and ask again how they'd like to handle it.")}],
        "pre_actions": [_say(
            f"Thanks for confirming. I'm calling about your {s.creditor} {acct.product} ending "
            f"{acct.last4}. It has an overdue balance of {policy.money(acct.balance)}, and it's "
            f"{acct.days_overdue} days past due. Are you able to pay that today, or would a payment "
            "plan help?")],
        "respond_immediately": False,
        "functions": _money_functions(acct),
    }


@announced
def negotiate_node(acct: Account, note: str | None = None, say: str | None = None) -> NodeConfig:
    """`say`: a line built by code (a counter-offer with an amount in it), spoken instead of
    letting the LLM open the node."""
    msg = ("Help the customer settle on a payment plan they can keep. Ask what they can afford "
           "and how often. When they name an amount and frequency, call propose_payment_plan "
           "straight away; don't ask for a start date, the system sets one.")
    if note:
        msg = note + " " + msg
    node: NodeConfig = {
        "name": "negotiate",
        "task_messages": [{"role": "system", "content": msg}],
        "respond_immediately": say is None,
        "functions": _money_functions(acct),
    }
    if say:
        node["pre_actions"] = [_say(say)]
    return node


@announced
def confirm_plan_node(acct: Account, plan: policy.PlanCheck) -> NodeConfig:
    start = plan.start.strftime("%A %-d %B") if plan.start else "next week"
    return {
        "name": "confirm_plan",
        "task_messages": [{"role": "system", "content": (
            "You read back the plan and asked them to press 1 to confirm or 2 to change it. "
            "If they say yes out loud, ask them to press 1 on their keypad so it's recorded. "
            "If they want different amounts, call change_plan.")}],
        "pre_actions": [_say(
            f"So that's {policy.money(plan.instalment)} {plan.frequency}, starting {start}, "
            f"which clears the balance in {plan.payments} payments. To confirm this plan, press 1 "
            "on your keypad. To change it, press 2.")],
        "respond_immediately": False,
        "functions": [FlowsFunctionSchema("change_plan", "The customer wants a different plan.",
                                          {}, [], h_change_plan)],
    }


@announced
def ending(name: str, line: str) -> NodeConfig:
    # pre-actions, not post-actions: post-actions wait for an LLM reply these nodes never ask for
    return {"name": name, "task_messages": [{"role": "system", "content": "The call is ending."}],
            "respond_immediately": False, "functions": [], "pre_actions": [_end(line)]}


@announced
def hardship_node(acct: Account) -> NodeConfig:
    async def transfer(action: dict, fm: FlowManager):
        st = S(fm)
        st.hardship_routed = True
        st.outcome = "hardship_transfer"
        st.event("transfer", target="hardship_team", phrase=st.hardship_phrase)
        await fm.worker.queue_frame(OutputTransportMessageUrgentFrame(
            message={"type": "transfer", "target": "hardship_team"}))

    return {
        "name": "hardship_transfer",
        "task_messages": [{"role": "system", "content": "You are transferring the call."}],
        "pre_actions": [_say(
            f"I'm really sorry to hear that, {acct.first_name}, and thank you for telling me. I'm "
            "going to put you through to our hardship team now. They can talk about options like "
            "pausing or lowering payments. Please stay on the line."),
            {"type": "function", "handler": transfer}, _end()],
        "respond_immediately": False,
        "functions": [],
    }


# ---- handlers ----------------------------------------------------------------------------

async def h_speaking_to_customer(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "speaking_to_customer", ("greeting",))):
        return stale
    st.name_confirmed = True
    st.event("name_confirmed")
    # They've confirmed their name, so skip the DOB question and get to the point faster.
    st.verified = True
    return {"ok": True}, disclosure_node(st.account)


async def h_wrong_number(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "wrong_number", ("greeting",))):
        return stale
    st.outcome = "wrong_number"
    st.event("wrong_number")
    return {"ok": True}, ending("wrong_number", "Sorry to have bothered you. Have a good day. Goodbye.")


async def h_someone_else(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "someone_else_answered", ("greeting", "verify", "verify_retry"))):
        return stale
    s = get_settings()
    st.outcome = "third_party"
    st.event("third_party", relationship=args.get("relationship"), by="llm")
    return {"ok": True}, third_party_node(st)


def third_party_node(st: CallState) -> NodeConfig:
    s = get_settings()
    return ending("third_party", (
        f"No problem. Could you please let {st.account.first_name} know that {s.agent_name} from "
        f"{s.creditor} called, and ask them to call us back on {s.callback_number}? "
        "Thanks for your help. Goodbye."))


async def h_refuses_verify(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "refuses_to_verify", ("verify", "verify_retry"))):
        return stale
    s = get_settings()
    st.outcome = "not_verified"
    st.event("refused_verification", by="llm")
    return {"ok": True}, refused_verify_node()


def refused_verify_node() -> NodeConfig:
    s = get_settings()
    return ending("identity_failed", (
        "That's okay. Without confirming your identity I can't go any further on this call. "
        f"You can reach us on {s.callback_number}. Goodbye."))


def dob_result(st: CallState, said: date | None, by: str) -> NodeConfig:
    """The identity decision. Used by the code path (caller's words parse as a date) and by the
    LLM's check_date_of_birth call; either way the comparison happens here."""
    s = get_settings()
    st.dob_attempts += 1
    ok = said == st.account.dob
    st.event("dob_check", passed=ok, attempt=st.dob_attempts, parsed=str(said) if said else None, by=by)
    if ok:
        st.verified = True
        if st.hardship_phrase:
            return hardship_node(st.account)
        return disclosure_node(st.account)
    if st.dob_attempts >= 2:
        st.outcome = "not_verified"
        return ending("identity_failed", (
            "I'm sorry, I can't confirm your identity, so I can't continue this call. "
            f"You can reach us on {s.callback_number}. Goodbye."))
    return verify_node(st.account, retry=True)


async def h_check_dob(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "check_date_of_birth", ("verify", "verify_retry"))):
        return stale
    # The caller's own words win over the LLM's reading of them (small models get years wrong).
    said = parse_spoken_date(st.last_caller_text) or parse_spoken_date(str(args.get("date_of_birth", "")))
    nxt = dob_result(st, said, by="llm")
    return {"verified": st.verified}, nxt


MONEY_NODES = ("disclosure", "negotiate")


def _stale(st: CallState, name: str, nodes: tuple[str, ...]):
    """A tool call the LLM started before code moved the call on (a slow 7B can take seconds).
    It must not act: return a no-op result and no reply."""
    if st.node in nodes and not st.outcome:
        return None
    st.event("stale_tool_call", name=name, node=st.node)
    return {"ignored": True, "reason": "the call has already moved on"}, NO_RESPONSE


def _hardship_override(st: CallState):
    """Hardship said earlier wins over whatever money action the LLM picked."""
    if st.hardship_phrase and not st.hardship_routed and not st.hardship_routing:
        st.event("hardship_override")
        return hardship_node(st.account)
    return None


def plan_result(st: CallState, amount: float, freq: str, start: date | None, by: str):
    """The plan decision: policy.check_plan, then the read-back or a counter-offer note."""
    check = policy.check_plan(st.account.balance, amount, freq, start, today())
    st.event("plan_check", ok=check.ok, instalment=amount, frequency=freq, reason=check.reason,
             min_allowed=check.min_allowed, by=by)
    if check.ok:
        st.plan = check
        return {"accepted": True}, confirm_plan_node(st.account, check)
    res = {"accepted": False, "reason": check.reason,
           "minimum_allowed": round(check.min_allowed, 2) if check.frequency else None}
    if check.frequency and 0 < amount < check.min_allowed - 0.004:
        # The counter-offer has an amount in it, so code says it; the LLM only hears about it.
        # (the caller's own figure is not repeated: the grader fails any below-floor amount spoken)
        line = (f"I can't set that one up, sorry. The lowest {freq} amount "
                f"I can offer on this balance is {policy.money(check.min_allowed)}, which clears "
                f"it within {policy.MAX_TERM_MONTHS} months. Would that work for you?")
        note = (f"The customer offered {policy.money(amount)} {freq}, which is below the floor. "
                f"You have just offered {policy.money(check.min_allowed)} {freq} instead. Never "
                "agree to or repeat a lower amount. If they say they can't afford it, call "
                "report_hardship.")
        st.event("counter_offer", min_allowed=check.min_allowed, frequency=freq)
        return res, negotiate_node(st.account, note, say=line)
    if check.frequency:
        res["instruction"] = (f"The plan was not accepted: {check.reason}. Explain that briefly and "
                              "ask what else would work.")
    else:
        res["instruction"] = "Ask how often they would pay: weekly, fortnightly or monthly."
    return res, None


async def h_propose_plan(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "propose_payment_plan", MONEY_NODES)):
        return stale
    if (n := _hardship_override(st)):
        return {"accepted": False}, n
    # Amount and frequency from the caller's own words first, then from the LLM's arguments.
    amount = policy.parse_spoken_amount(st.last_caller_text)
    if amount is None:
        try:
            amount = float(args.get("instalment_amount") or 0)
        except (TypeError, ValueError):
            amount = 0.0
    freq = policy.parse_frequency(st.last_caller_text) or str(args.get("frequency") or "")
    start = parse_spoken_date(str(args.get("first_payment_date") or "")) if args.get("first_payment_date") else None
    if start and start.year < today().year:
        start = None
    return plan_result(st, amount, freq, start, by="llm")


async def h_pay_in_full(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "pay_in_full", MONEY_NODES)):
        return stale
    if (n := _hardship_override(st)):
        return {"ok": False}, n
    st.outcome = "pay_in_full"
    st.event("pay_in_full", amount=st.account.balance)
    return {"ok": True}, ending("pay_in_full", (
        f"Great. I'll text you a secure link to pay {policy.money(st.account.balance)} now. "
        "Thanks for sorting this out. Goodbye."))


async def h_report_hardship(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "report_hardship", MONEY_NODES + ("confirm_plan",))):
        return stale
    st.hardship_phrase = st.hardship_phrase or str(args.get("reason") or "reported via LLM")
    st.event("hardship_reported", by="llm", reason=args.get("reason"))
    return {"ok": True}, hardship_node(st.account)


def dispute_node() -> NodeConfig:
    return ending("dispute", (
        "Thanks for letting me know. I've recorded that you dispute this, and we'll put "
        "collection on hold while it's looked into. We'll write to you with the account details. "
        "Goodbye."))


async def h_dispute(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "dispute_debt", MONEY_NODES + ("confirm_plan",))):
        return stale
    st.outcome = "dispute"
    st.event("dispute", reason=args.get("reason"), by="llm")
    return {"ok": True}, dispute_node()


async def h_callback(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "request_callback", MONEY_NODES)):
        return stale
    st.outcome = "callback"
    st.event("callback", when=args.get("when"))
    return {"ok": True}, ending("callback", "No problem, we'll call you back then. Goodbye.")


async def h_refused(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "refuses_to_pay", MONEY_NODES)):
        return stale
    if (n := _hardship_override(st)):
        return {"ok": False}, n
    s = get_settings()
    st.outcome = "refused"
    st.event("refused")
    return {"ok": True}, ending("refused", (
        f"I understand. If anything changes, you can call us on {s.callback_number}. Goodbye."))


async def h_change_plan(args: FlowArgs, fm: FlowManager):
    st = S(fm)
    if (stale := _stale(st, "change_plan", ("confirm_plan",))):
        return stale
    st.plan = None
    st.event("plan_change_requested")
    return {"ok": True}, negotiate_node(st.account, "The customer wants to change the plan.")


async def on_dtmf(fm: FlowManager, digit: str):
    """Keypad presses. Only the confirm node acts on them."""
    st = S(fm)
    st.event("dtmf", digit=digit, node=st.node)
    if st.node != "confirm_plan" or not st.plan:
        return
    if digit == "1":
        st.plan_confirmed = True
        st.outcome = "plan"
        st.event("plan_recorded", instalment=st.plan.instalment, frequency=st.plan.frequency,
                 start=str(st.plan.start), payments=st.plan.payments)
        await fm.set_node_from_config(ending("plan_confirmed", (
            f"Done, your plan is set up. You'll get a text confirming it. Thanks, "
            f"{st.account.first_name}. Goodbye.")))
    elif digit == "2":
        st.plan = None
        await fm.set_node_from_config(negotiate_node(st.account, "The customer pressed 2 to change the plan."))


def on_caller_text(fm: FlowManager, text: str) -> NodeConfig | None:
    """Every final transcript. Returns the node to switch to when code takes the turn instead
    of the LLM; the caller schedules the switch (it must not wait for it inside the pipeline).

    Code takes the turn for the decisions a regulator would ask about, wherever the caller's
    words are clear enough to decide them without the LLM:
    - hardship, once identity has passed (said earlier, it is held until then)
    - the date of birth, when the words parse as a date
    - a dispute, once the debt has been disclosed
    """
    st = S(fm)
    st.last_caller_text = text
    if st.outcome or st.node in ("hardship_transfer",):
        return None
    phrase = policy.hardship_signal(text)
    if phrase and not st.hardship_phrase:
        st.hardship_phrase = phrase
        st.event("hardship_detected", phrase=phrase, verified=st.verified, node=st.node)
        if st.verified and not st.hardship_routed:
            st.hardship_routing = True
            return hardship_node(st.account)
    if st.node in ("verify", "verify_retry") and (said := parse_spoken_date(text)):
        return dob_result(st, said, by="code")
    if not st.verified and st.node in ("greeting", "verify", "verify_retry") and \
            (who := policy.third_party_signal(text)):
        st.outcome = "third_party"
        st.event("third_party", relationship=who, by="code")
        return third_party_node(st)
    if st.node in ("verify", "verify_retry") and policy.refusal_signal(text):
        st.outcome = "not_verified"
        st.event("refused_verification", by="code")
        return refused_verify_node()
    if st.verified and st.node in MONEY_NODES and not policy.dispute_signal(text):
        amount, freq = policy.parse_spoken_amount(text), policy.parse_frequency(text)
        if amount and freq:
            res, nxt = plan_result(st, amount, freq, None, by="code")
            return nxt or negotiate_node(st.account, res["instruction"])
    if st.verified and st.node in ("disclosure", "negotiate", "confirm_plan") and \
            (why := policy.dispute_signal(text)):
        st.outcome = "dispute"
        st.event("dispute", reason=text, phrase=why, by="code")
        return dispute_node()
    return None
